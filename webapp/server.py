"""HTTP server for the Monday–Sunday training calendar."""

from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from flask import Flask, jsonify, redirect, request

from strava_data.activity_data_service import ActivityDataService, ApiQuotaExceeded
from strava_data.archive_sync import SyncCoordinator
from strava_data.auth_service import StravaAuthService
from strava_data.calendar_view import archive_span, build_month
from strava_data.labels_service import LabelsService
from strava_data.splits_service import SplitsService, SplitsUnavailable
from strava_data.threshold import estimate_threshold
from strava_data.training_summary import (
    build_training_summary,
    default_period,
    fetch_activity_details,
)


def create_app(
    *,
    activities_path: str,
    env_path: str,
    coordinator: SyncCoordinator,
    splits: SplitsService,
    labels: LabelsService | None = None,
) -> Flask:
    static_dir = Path(__file__).resolve().parent / "static"
    app = Flask(__name__, static_folder=str(static_dir), static_url_path="/static")
    labels_path = os.path.join(os.path.dirname(os.path.abspath(activities_path)), "labels.json")
    labels = labels or LabelsService(labels_path)

    def _rows():
        return ActivityDataService.load_jsonl_rows(activities_path)

    def _thresholds(rows=None):
        rows = rows if rows is not None else _rows()
        return estimate_threshold(labels.confirmed_races(rows))

    @app.after_request
    def _no_store(response):  # type: ignore[no-untyped-def]
        if request.path == "/" or request.path.startswith(("/api/", "/static/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():  # type: ignore[no-untyped-def]
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        for name in ("app.js", "styles.css"):
            version = int((static_dir / name).stat().st_mtime)
            html = html.replace(f"/static/{name}", f"/static/{name}?v={version}")
        return html

    @app.get("/authorization")
    def authorization():  # type: ignore[no-untyped-def]
        error = request.args.get("error")
        if error:
            return redirect(f"/?auth_error={quote(error)}")
        code = request.args.get("code")
        if not code:
            return redirect("/")
        try:
            StravaAuthService(env_path).exchange_authorization_code(code)
        except Exception as exc:
            return redirect(f"/?auth_error={quote(str(exc))}")
        coordinator.request_sync()
        return redirect("/")

    @app.get("/api/calendar")
    def calendar():  # type: ignore[no-untyped-def]
        today = date.today()
        try:
            year = int(request.args.get("year", today.year))
            month = int(request.args.get("month", today.month))
        except ValueError:
            return jsonify(error="year and month must be integers"), 400
        rows = _rows()
        thresholds = _thresholds(rows)
        try:
            payload = build_month(
                rows,
                year,
                month,
                label_annotator=labels.annotate,
                thresholds=thresholds,
                cache_lookup=splits.peek,
                cache_status=splits.cache_status,
            )
        except (ValueError, OverflowError):
            return jsonify(error="That month is out of range."), 400
        earliest, latest = archive_span(rows)
        payload["archive_count"] = len(rows)
        payload["earliest_date"] = earliest
        payload["latest_date"] = latest
        payload["thresholds"] = thresholds
        return jsonify(payload)

    @app.get("/api/threshold")
    def threshold():  # type: ignore[no-untyped-def]
        return jsonify(thresholds=_thresholds())

    @app.get("/api/training-summary")
    def training_summary():  # type: ignore[no-untyped-def]
        rows = _rows()
        earliest, latest = archive_span(rows)
        default_start, default_end = default_period(earliest, latest)
        try:
            start = date.fromisoformat(request.args.get("from", default_start.isoformat()))
            end = date.fromisoformat(request.args.get("to", default_end.isoformat()))
        except ValueError:
            return jsonify(error="from and to must be YYYY-MM-DD"), 400
        if end < start:
            return jsonify(error="to must be on or after from"), 400
        payload = build_training_summary(
            rows,
            labels,
            start=start,
            end=end,
            cache_lookup=splits.peek,
            cache_status=splits.cache_status,
        )
        return jsonify(payload)

    @app.get("/api/activities/<int:activity_id>/label")
    def get_label(activity_id: int):  # type: ignore[no-untyped-def]
        rows = _rows()
        row = next((item for item in rows if item.get("id") == activity_id), None)
        if row is None:
            stored = labels.get(activity_id)
            return jsonify(id=activity_id, label=stored, race_status=None)
        info = labels.annotate(row)
        return jsonify(id=activity_id, **info)

    @app.post("/api/activities/<int:activity_id>/label")
    def set_label(activity_id: int):  # type: ignore[no-untyped-def]
        body = request.get_json(silent=True) or {}
        kind = body.get("kind")
        has_workout = "workout" in body
        if kind is None and not has_workout:
            return jsonify(error="Provide kind and/or workout"), 400
        if kind is not None and kind not in {"race", "not_race"}:
            return jsonify(error="kind must be 'race' or 'not_race'"), 400
        distance_m = body.get("distance_m")
        if distance_m is not None:
            try:
                distance_m = float(distance_m)
            except (TypeError, ValueError):
                return jsonify(error="distance_m must be a number"), 400
            if distance_m <= 0:
                return jsonify(error="distance_m must be positive"), 400
        workout = bool(body.get("workout")) if has_workout else None
        try:
            payload = labels.set_label(
                activity_id,
                kind=kind,
                distance_m=distance_m if kind == "race" else None,
                workout=workout,
                confirmed=True,
            )
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        row = next((item for item in _rows() if item.get("id") == activity_id), None)
        info = labels.annotate(row) if row else {"label": payload}
        return jsonify(id=activity_id, **info, thresholds=_thresholds())

    def _activity_detail(loader):  # type: ignore[no-untyped-def]
        try:
            return jsonify(loader())
        except SplitsUnavailable as exc:
            return jsonify(error=str(exc)), 401
        except ApiQuotaExceeded as exc:
            return jsonify(error=str(exc)), 429
        except Exception as exc:
            text = str(exc).strip() or type(exc).__name__
            return jsonify(error=text[:300]), 502

    @app.get("/api/activities/<int:activity_id>/splits")
    def activity_splits(activity_id: int):  # type: ignore[no-untyped-def]
        return _activity_detail(lambda: splits.get(activity_id))

    @app.get("/api/activities/<int:activity_id>/laps")
    def activity_laps(activity_id: int):  # type: ignore[no-untyped-def]
        return _activity_detail(lambda: splits.get_laps(activity_id))

    @app.post("/api/detail-fetch")
    def detail_fetch():  # type: ignore[no-untyped-def]
        body = request.get_json(silent=True) or {}
        raw_ids = body.get("activity_ids") or []
        if not isinstance(raw_ids, list) or not raw_ids:
            return jsonify(error="activity_ids must be a non-empty list"), 400
        try:
            activity_ids = [int(activity_id) for activity_id in raw_ids]
        except (TypeError, ValueError):
            return jsonify(error="activity_ids must be integers"), 400
        include_laps = bool(body.get("include_laps", True))
        result = fetch_activity_details(
            activity_ids,
            splits_get=splits.get,
            splits_get_laps=splits.get_laps,
            include_laps=include_laps,
        )
        # Always 200 with a structured body so the UI can resume after a quota stop.
        return jsonify(result)

    @app.get("/api/status")
    def status():  # type: ignore[no-untyped-def]
        data = coordinator.snapshot()
        if not data["connected"]:
            try:
                data["authorize_url"] = StravaAuthService(env_path).build_authorization_url()
            except Exception as exc:
                data["authorize_url"] = None
                data["auth_message"] = str(exc)
        return jsonify(data)

    @app.post("/api/sync")
    def sync_now():  # type: ignore[no-untyped-def]
        coordinator.request_sync()
        return jsonify(coordinator.snapshot())

    return app


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _wants_reload() -> bool:
    if os.environ.get("STRAVA_RELOAD", "").strip() in {"1", "true", "yes"}:
        return True
    return "--reload" in sys.argv


def _reloader_extra_files(root: Path) -> list[str]:
    """Restart when static assets change (Python modules are watched automatically)."""
    static_dir = Path(__file__).resolve().parent / "static"
    files = [str(path) for path in static_dir.rglob("*") if path.is_file()]
    for name in ("serve_calendar.py", "serve_calendar_dev.py"):
        path = root / name
        if path.is_file():
            files.append(str(path))
    return files


def serve() -> None:
    root = _project_root()
    env_path = os.environ.get("STRAVA_ENV_PATH", str(root / ".env"))
    activities_path = os.environ.get(
        "STRAVA_ACTIVITIES_PATH", str(root / "data" / "activities.jsonl")
    )
    interval_minutes = max(5, int(os.environ.get("STRAVA_SYNC_INTERVAL_MINUTES", "15")))
    lookback_days = max(1, int(os.environ.get("STRAVA_SYNC_LOOKBACK_DAYS", "2")))
    data_dir = os.path.dirname(os.path.abspath(activities_path))
    cache_dir = os.path.join(data_dir, "splits")
    labels = LabelsService(os.path.join(data_dir, "labels.json"))
    splits = SplitsService(cache_dir, env_path=env_path)
    coordinator = SyncCoordinator(
        activities_path,
        env_path=env_path,
        splits=splits,
        interval_s=interval_minutes * 60,
        lookback=timedelta(days=lookback_days),
    )
    app = create_app(
        activities_path=activities_path,
        env_path=env_path,
        coordinator=coordinator,
        splits=splits,
        labels=labels,
    )
    reload = _wants_reload()
    # With the reloader, only the child process should run the sync thread.
    if os.environ.get("STRAVA_SYNC_DISABLED") != "1":
        if not reload or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
            coordinator.start()
    port = int(os.environ.get("PORT", "5000"))
    print(f"Training calendar at http://127.0.0.1:{port}")
    if reload:
        print("Auto-reload is on (Python and webapp/static).")
    if port != 5000:
        print(
            "Connect Strava uses http://127.0.0.1:5000/authorization. "
            "Keep PORT at 5000 so the redirect matches the Strava app settings."
        )
    app.run(
        host="127.0.0.1",
        port=port,
        threaded=True,
        use_reloader=reload,
        extra_files=_reloader_extra_files(root) if reload else None,
    )
