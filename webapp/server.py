"""HTTP server for the Monday–Sunday training calendar."""

from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from flask import Flask, jsonify, redirect, request

from strava_data.activity_data_service import ActivityDataService, ApiQuotaExceeded
from strava_data.archive_sync import SyncCoordinator
from strava_data.auth_service import StravaAuthService
from strava_data.calendar_view import archive_span, build_month
from strava_data.splits_service import SplitsService, SplitsUnavailable


def create_app(
    *,
    activities_path: str,
    env_path: str,
    coordinator: SyncCoordinator,
    splits: SplitsService,
) -> Flask:
    static_dir = Path(__file__).resolve().parent / "static"
    app = Flask(__name__, static_folder=str(static_dir), static_url_path="/static")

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
        rows = ActivityDataService.load_jsonl_rows(activities_path)
        try:
            payload = build_month(rows, year, month)
        except (ValueError, OverflowError):
            return jsonify(error="That month is out of range."), 400
        earliest, latest = archive_span(rows)
        payload["archive_count"] = len(rows)
        payload["earliest_date"] = earliest
        payload["latest_date"] = latest
        return jsonify(payload)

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


def serve() -> None:
    root = _project_root()
    env_path = os.environ.get("STRAVA_ENV_PATH", str(root / ".env"))
    activities_path = os.environ.get(
        "STRAVA_ACTIVITIES_PATH", str(root / "data" / "activities.jsonl")
    )
    interval_minutes = max(5, int(os.environ.get("STRAVA_SYNC_INTERVAL_MINUTES", "15")))
    lookback_days = max(1, int(os.environ.get("STRAVA_SYNC_LOOKBACK_DAYS", "2")))
    cache_dir = os.path.join(os.path.dirname(os.path.abspath(activities_path)), "splits")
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
    )
    if os.environ.get("STRAVA_SYNC_DISABLED") != "1":
        coordinator.start()
    port = int(os.environ.get("PORT", "5000"))
    print(f"Training calendar at http://127.0.0.1:{port}")
    if port != 5000:
        print(
            "Connect Strava uses http://127.0.0.1:5000/authorization. "
            "Keep PORT at 5000 so the redirect matches the Strava app settings."
        )
    app.run(host="127.0.0.1", port=port, threaded=True, use_reloader=False)
