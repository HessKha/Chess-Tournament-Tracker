"""
Public API for the notifications module.
app.py imports only from here.
"""
from .db import bootstrap_db
from .events import detect_events, update_snapshots
from .queue import enqueue_for_subscriptions, flush_pending

_config: dict = {}


def init_notif(config: dict) -> None:
    """Idempotent. Call once at app startup."""
    global _config
    _config = config
    bootstrap_db(config['db_path'])
    # Inject config into routes blueprint
    try:
        from .routes import _init_routes_config
        _init_routes_config(config)
    except Exception:
        pass


def detect_and_notify(ref: str, new_data: dict) -> None:
    """
    1. Diff new_data against stored snapshots.
    2. For each event, resolve subscriptions and enqueue notifications.
    3. Update snapshots for future diffs.
    """
    events = detect_events(ref, new_data, _config['db_path'])
    if events:
        enqueue_for_subscriptions(events, _config)
    update_snapshots(ref, new_data, _config['db_path'])


def flush_pending_queue() -> dict:
    """Attempt delivery of all pending/retryable queue items."""
    return flush_pending(_config)
