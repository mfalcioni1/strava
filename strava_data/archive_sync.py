"""Keep the on-disk activity archive current for the training calendar."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from strava_data.activity_data_service import (
    ActivityDataService,
    ActivityRecord,
    ApiQuotaExceeded,
    _quantity_num,
    _timedelta_seconds,
    _type_label,
)
from strava_data.auth_service import StravaAuthService
from strava_data.splits_service import SplitsService

# Far enough back to cover every Strava activity, recent enough to be a real timestamp.
EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)
LOOKBACK = timedelta(days=2)
DETAIL_REFRESH = timedelta(hours=12)


@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    history_complete: bool = False
    stop_reason: str | None = None


def state_path_for(activities_path: str) -> str:
    parent = os.path.dirname(os.path.abspath(activities_path))
    return os.path.join(parent, "web_sync_state.json")


def _load_state(path: str) -> dict[str, Any]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(path: str, state: dict[str, Any]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    os.replace(tmp, path)


def _round(value: float | None, places: int) -> float | None:
    if value is None:
        return None
    return round(float(value), places)


def _as_float(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    return None


def summary_fingerprint(activity: Any) -> tuple[Any, ...]:
    """Fields a summary list row can change when the athlete edits the activity."""
    return (
        (getattr(activity, "name", None) or "").strip(),
        _type_label(getattr(activity, "sport_type", None)),
        _round(_quantity_num(getattr(activity, "distance", None)), 0),
        _round(_timedelta_seconds(getattr(activity, "moving_time", None)), 0),
        _round(_timedelta_seconds(getattr(activity, "elapsed_time", None)), 0),
    )


def row_fingerprint(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        (row.get("name") or "").strip(),
        row.get("sport_type"),
        _round(_as_float(row.get("distance_m")), 0),
        _round(_as_float(row.get("moving_time_s")), 0),
        _round(_as_float(row.get("elapsed_time_s")), 0),
    )


def _merged_row(old: dict[str, Any] | None, record: ActivityRecord) -> dict[str, Any]:
    new_row = json.loads(
        json.dumps(
            record.to_json_dict(),
            ensure_ascii=False,
            default=ActivityDataService._json_default,
        )
    )
    if old is None:
        return new_row
    return {**old, **{key: value for key, value in new_row.items() if value is not None}}


def _record_changes(old: dict[str, Any] | None, record: ActivityRecord) -> bool:
    if old is None:
        return True
    return _merged_row(old, record) != old


def _unchanged(activity: Any, row: dict[str, Any] | None) -> bool:
    if not row or not row.get("fetched_detail"):
        return False
    return summary_fingerprint(activity) == row_fingerprint(row)


def _refresh_due(state: dict[str, Any], now: datetime, interval: timedelta) -> bool:
    raw = state.get("last_detail_refresh_at")
    if not isinstance(raw, str) or not raw:
        return True
    try:
        then = datetime.fromisoformat(raw)
    except ValueError:
        return True
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return now - then >= interval


def sync_archive(
    svc: ActivityDataService,
    activities_path: str,
    *,
    splits: SplitsService | None = None,
    lookback: timedelta = LOOKBACK,
    detail_refresh: timedelta = DETAIL_REFRESH,
    now: datetime | None = None,
    on_checkpoint: Callable[[int, int], None] | None = None,
) -> SyncResult:
    """
    Fill any gap since the newest stored activity, then refresh a short recent window.

    The recent window is what makes late uploads and edits show up. Detail (including
    the description used as notes) is refetched for that window at most every
    ``detail_refresh``, and immediately when the name, distance, or time changed.
    """
    now = now or datetime.now(timezone.utc)
    state_path = state_path_for(activities_path)
    state = _load_state(state_path)
    result = SyncResult(history_complete=bool(state.get("history_complete")))

    if not result.history_complete:
        rows = ActivityDataService.load_jsonl_rows(activities_path)
        since = ActivityDataService.latest_start_date(rows) or EPOCH
        added, updated = svc.update_jsonl(
            activities_path,
            since=since,
            fetch_detail=True,
            on_checkpoint=on_checkpoint,
        )
        result.added += added
        result.updated += updated
        result.stop_reason = svc._sync_stop_reason
        if result.stop_reason:
            return result
        # An empty archive stays incomplete so the next poll can pick up a first activity.
        if ActivityDataService.latest_start_date(
            ActivityDataService.load_jsonl_rows(activities_path)
        ) is None:
            return result
        state["history_complete"] = True
        result.history_complete = True
        _save_state(state_path, state)

    recent = _sync_recent(
        svc,
        activities_path,
        splits=splits,
        lookback=lookback,
        detail_refresh=detail_refresh,
        now=now,
        state=state,
        state_path=state_path,
        on_checkpoint=on_checkpoint,
    )
    result.added += recent.added
    result.updated += recent.updated
    result.stop_reason = recent.stop_reason
    result.history_complete = True
    return result


def _sync_recent(
    svc: ActivityDataService,
    activities_path: str,
    *,
    splits: SplitsService | None,
    lookback: timedelta,
    detail_refresh: timedelta,
    now: datetime,
    state: dict[str, Any],
    state_path: str,
    on_checkpoint: Callable[[int, int], None] | None,
) -> SyncResult:
    rows = ActivityDataService.load_jsonl_rows(activities_path)
    latest = ActivityDataService.latest_start_date(rows)
    result = SyncResult(history_complete=True)
    if latest is None:
        return result
    after = latest - lookback
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)

    existing: dict[int, dict[str, Any]] = {}
    for row in rows:
        if row.get("id") is not None:
            existing[int(row["id"])] = row

    force = _refresh_due(state, now, detail_refresh)
    pending: list[ActivityRecord] = []

    def flush() -> None:
        changed_records: list[ActivityRecord] = []
        changed_ids: list[int] = []
        for record in pending:
            old = existing.get(record.id)
            if not _record_changes(old, record):
                continue
            changed_records.append(record)
            if old is not None:
                changed_ids.append(record.id)
            existing[record.id] = _merged_row(old, record)
        pending.clear()
        if not changed_records:
            return
        added, updated = ActivityDataService.merge_records_jsonl(
            changed_records, activities_path
        )
        result.added += added
        result.updated += updated
        if splits is not None:
            for activity_id in changed_ids:
                splits.invalidate(activity_id)
        if on_checkpoint is not None:
            on_checkpoint(result.added, result.updated)

    try:
        for summary in svc.iter_activity_summaries_after(after):
            if summary.id is None:
                continue
            activity_id = int(summary.id)
            row = existing.get(activity_id)
            if row is not None and _unchanged(summary, row) and not force:
                continue
            if not svc._can_make_request():
                result.stop_reason = result.stop_reason or "request budget exhausted"
                break
            try:
                record = svc.activity_to_record(summary, fetch_detail=True)
            except ApiQuotaExceeded as exc:
                result.stop_reason = str(exc)
                break
            pending.append(record)
            if len(pending) >= 10:
                flush()
    finally:
        flush()

    result.stop_reason = result.stop_reason or svc._sync_stop_reason
    if result.stop_reason is None and force:
        state["last_detail_refresh_at"] = now.isoformat()
        _save_state(state_path, state)
    return result


class SyncCoordinator:
    """Runs :func:`sync_archive` on a timer without overlapping syncs."""

    def __init__(
        self,
        activities_path: str,
        *,
        env_path: str | None = None,
        splits: SplitsService | None = None,
        service_factory: Callable[[], ActivityDataService] | None = None,
        interval_s: float = 900,
        lookback: timedelta = LOOKBACK,
    ) -> None:
        self.activities_path = activities_path
        self.env_path = env_path
        self.splits = splits
        self.interval_s = interval_s
        self.lookback = lookback
        self._service_factory = service_factory or (
            lambda: ActivityDataService(StravaAuthService(env_path))
        )
        self._sync_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._cached_revision: str | None = None
        self._cached_count = 0
        state = _load_state(state_path_for(activities_path))
        self._status: dict[str, Any] = {
            "state": "idle",
            "message": "Not synced yet",
            "last_sync_at": None,
            "last_error": None,
            "added": 0,
            "updated": 0,
            "history_complete": bool(state.get("history_complete")),
        }

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="strava-sync", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sync_once()
            self._wake.wait(self.interval_s)
            self._wake.clear()

    def connected(self) -> bool:
        return StravaAuthService(self.env_path).has_refresh_token()

    def request_sync(self) -> None:
        """Ask the background loop to sync. Runs inline when the loop is not started."""
        if not self.connected():
            self._update(
                state="needs_auth",
                message="Connect Strava to keep this log up to date.",
                last_error=None,
            )
            return
        self._update(state="syncing", message="Syncing with Strava…", last_error=None)
        if self._thread and self._thread.is_alive():
            self._wake.set()
            return
        self.sync_once()

    def sync_once(self) -> None:
        if not self._sync_lock.acquire(blocking=False):
            return
        try:
            if not self.connected():
                self._update(
                    state="needs_auth",
                    message="Connect Strava to keep this log up to date.",
                    last_error=None,
                )
                return
            self._update(state="syncing", message="Syncing with Strava…", last_error=None)
            svc = self._service_factory()

            def on_checkpoint(added: int, updated: int) -> None:
                written = added + updated
                self._update(
                    state="syncing",
                    message=f"Syncing with Strava… {written} activities written",
                )

            result = sync_archive(
                svc,
                self.activities_path,
                splits=self.splits,
                lookback=self.lookback,
                on_checkpoint=on_checkpoint,
            )
            synced_at = datetime.now(timezone.utc).isoformat()
            if result.stop_reason:
                print(f"Strava sync paused: {result.stop_reason}")
                self._update(
                    state="limited",
                    message=result.stop_reason,
                    last_error=result.stop_reason,
                    added=result.added,
                    updated=result.updated,
                    history_complete=result.history_complete,
                    last_sync_at=synced_at,
                )
                return
            message = "Up to date"
            if result.added or result.updated:
                message = f"Added {result.added}, updated {result.updated}"
                print(f"Strava sync: {message}")
            self._update(
                state="idle",
                message=message,
                last_error=None,
                added=result.added,
                updated=result.updated,
                history_complete=result.history_complete,
                last_sync_at=synced_at,
            )
        except Exception as exc:
            text = str(exc).strip() or type(exc).__name__
            print(f"Strava sync failed: {text}")
            self._update(state="error", message=text, last_error=text)
        finally:
            self._sync_lock.release()

    def snapshot(self) -> dict[str, Any]:
        revision, count = self._archive_facts()
        with self._status_lock:
            data = dict(self._status)
        data["revision"] = revision
        data["activity_count"] = count
        data["connected"] = self.connected()
        data["interval_minutes"] = max(1, int(round(self.interval_s / 60)))
        return data

    def _update(self, **changes: Any) -> None:
        with self._status_lock:
            self._status.update(changes)

    def _archive_facts(self) -> tuple[str | None, int]:
        path = self.activities_path
        if not os.path.isfile(path):
            self._cached_revision = None
            self._cached_count = 0
            return None, 0
        stat = os.stat(path)
        revision = f"{stat.st_mtime_ns}:{stat.st_size}"
        if revision == self._cached_revision:
            return revision, self._cached_count
        count = len(ActivityDataService.load_jsonl_rows(path))
        self._cached_revision = revision
        self._cached_count = count
        return revision, count
