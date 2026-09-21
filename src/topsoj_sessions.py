"""Redis-backed server-side sessions for TOPSOJ.

Why this exists (incident 2026-09-21): sessions lived in a cachelib file
directory. Cookie-less crawlers mint ~25k csrf-only sessions a day; once the
directory passed SESSION_FILE_THRESHOLD, cachelib re-opened every file and
evicted the oldest sessions on *every* write -- 100% CPU on all workers, 30s+
requests, and real users silently logged out.

Activation is opt-in: set TOPSOJ_SESSION_REDIS_URL (e.g.
redis://127.0.0.1:6380/0). Unset, or Redis unreachable at boot, leaves the
stock filesystem interface in place, so rollback is "unset the variable and
restart".

Behaviour kept identical to the filesystem backend on purpose:
  * values are pickled, exactly as cachelib did, so tuples/sets/datetimes in
    the session round-trip unchanged (flask-session redis default is msgpack,
    which would turn tuples and sets into lists);
  * the same "session:" key prefix and cookie are used, and a Redis miss falls
    back to the legacy session file and migrates it, so nobody is logged out by
    the switch. The legacy file is removed once copied so a later logout or
    regenerate() cannot be undone by a stale file.

Deliberate difference: a session holding nothing but a CSRF token expires after
ANON_SESSION_TTL instead of PERMANENT_SESSION_LIFETIME, so crawler sessions
cannot pile up. Any other key (login, drafts, flashes, ...) gets the full TTL.
"""
import logging
import os
import pickle
from datetime import timedelta

from cachelib.file import FileSystemCache
from flask_session.redis import RedisSessionInterface

logger = logging.getLogger("TOPSOJ")

ANON_SESSION_TTL = timedelta(
    hours=float(os.environ.get("TOPSOJ_ANON_SESSION_TTL_HOURS", "24"))
)
_DISPOSABLE_KEYS = frozenset({"csrf_token", "_permanent"})


class _PickleSerializer:
    @staticmethod
    def encode(session):
        return pickle.dumps(dict(session), protocol=pickle.HIGHEST_PROTOCOL)

    @staticmethod
    def decode(data):
        return pickle.loads(data)


class TopsojRedisSessionInterface(RedisSessionInterface):
    def __init__(self, app, client, legacy_dir=None, **kwargs):
        super().__init__(app, client=client, **kwargs)
        self.serializer = _PickleSerializer()
        self._lifetime = app.permanent_session_lifetime
        # threshold=0: never count or prune the legacy directory from here.
        self._legacy = (
            FileSystemCache(legacy_dir, threshold=0, mode=0o600)
            if legacy_dir and os.path.isdir(legacy_dir)
            else None
        )

    @staticmethod
    def _ttl_for(data, full_lifetime):
        if set(data) <= _DISPOSABLE_KEYS:
            return min(ANON_SESSION_TTL, full_lifetime)
        return full_lifetime

    def _retrieve_session_data(self, store_id):
        raw = self.client.get(store_id)
        if raw:
            return self.serializer.decode(raw)
        if self._legacy is None:
            return None
        try:
            data = self._legacy.get(store_id)
        except Exception:  # corrupt legacy file must not break the request
            logger.warning("legacy session unreadable: %s", store_id, exc_info=True)
            return None
        if not isinstance(data, dict):
            return None
        ttl = self._ttl_for(data, self._lifetime)
        self.client.set(
            name=store_id,
            value=pickle.dumps(data, protocol=pickle.HIGHEST_PROTOCOL),
            ex=int(ttl.total_seconds()),
        )
        self._legacy.delete(store_id)
        return data

    def _delete_session(self, store_id):
        self.client.delete(store_id)
        if self._legacy is not None:
            try:
                self._legacy.delete(store_id)
            except Exception:
                logger.warning("legacy session delete failed: %s", store_id, exc_info=True)

    def _upsert_session(self, session_lifetime, session, store_id):
        ttl = self._ttl_for(session, session_lifetime)
        self.client.set(
            name=store_id,
            value=self.serializer.encode(session),
            ex=int(ttl.total_seconds()),
        )


def install_redis_sessions(app):
    """Swap in the Redis interface if configured. Returns True when active."""
    url = os.environ.get("TOPSOJ_SESSION_REDIS_URL", "").strip()
    if not url:
        return False
    try:
        import redis

        kwargs = dict(socket_timeout=2, socket_connect_timeout=2, health_check_interval=30)
        try:  # redis-py 8 probes a command Redis 7 lacks and logs an error per connection
            from redis.maint_notifications import MaintNotificationsConfig

            kwargs["maint_notifications_config"] = MaintNotificationsConfig(enabled=False)
        except ImportError:
            pass
        client = redis.Redis.from_url(url, **kwargs)
        client.ping()
    except Exception:
        logger.error(
            "TOPSOJ_SESSION_REDIS_URL is set but Redis is unreachable; "
            "staying on filesystem sessions",
            exc_info=True,
        )
        return False
    app.session_interface = TopsojRedisSessionInterface(
        app,
        client,
        legacy_dir=app.config.get("SESSION_FILE_DIR"),
        key_prefix=app.config.get("SESSION_KEY_PREFIX", "session:"),
        use_signer=app.config.get("SESSION_USE_SIGNER", False),
        permanent=app.config.get("SESSION_PERMANENT", True),
        sid_length=app.config.get("SESSION_ID_LENGTH", 32),
    )
    logger.info("Sessions: redis backend active (legacy file fallback %s)",
                "on" if app.session_interface._legacy else "off")
    return True
