from datetime import datetime, timedelta
import hashlib
import hmac
import secrets

from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer
from werkzeug.datastructures import CallbackDict
from werkzeug.security import check_password_hash
from flask.sessions import SessionInterface, SessionMixin
from sqlalchemy import or_

from app.models import LoginAttempt, PasswordResetToken, ServerSessionRecord, User, db
from app.services.common import utc_now

MAX_FAILED_ATTEMPTS = 5
BLOCK_WINDOW_MINUTES = 15
RECOVERY_MAX_ATTEMPTS = 5
RECOVERY_WINDOW_MINUTES = 15
RECOVERY_IP_MAX_ATTEMPTS = 15


class DatabaseSession(CallbackDict, SessionMixin):
    def __init__(self, initial=None, sid=None, new=False):
        def on_update(_self):
            _self.modified = True

        super().__init__(initial, on_update)
        self.sid = sid
        self.new = new
        self.modified = False
        self.previous_sid = None

    def rotate(self):
        self.previous_sid = self.sid
        self.sid = secrets.token_urlsafe(32)
        self.new = True
        self.modified = True


class DatabaseSessionInterface(SessionInterface):
    salt = "fundaprofaces-v3-server-session"

    def _serializer(self, app):
        return URLSafeSerializer(app.secret_key, salt=self.salt)

    def open_session(self, app, request):
        cookie_name = app.config["SESSION_COOKIE_NAME"]
        signed_sid = request.cookies.get(cookie_name)
        if not signed_sid:
            return DatabaseSession(sid=secrets.token_urlsafe(32), new=True)
        try:
            sid = self._serializer(app).loads(signed_sid)
        except BadSignature:
            return DatabaseSession(sid=secrets.token_urlsafe(32), new=True)
        if not isinstance(sid, str) or len(sid) > 64:
            return DatabaseSession(sid=secrets.token_urlsafe(32), new=True)
        record = db.session.get(ServerSessionRecord, sid)
        if record is None:
            return DatabaseSession(sid=secrets.token_urlsafe(32), new=True)
        if record.expires_at <= utc_now():
            db.session.delete(record)
            db.session.commit()
            return DatabaseSession(sid=secrets.token_urlsafe(32), new=True)
        return DatabaseSession(dict(record.data), sid=sid)

    def save_session(self, app, session, response):
        cookie_name = app.config["SESSION_COOKIE_NAME"]
        if session.previous_sid:
            db.session.query(ServerSessionRecord).filter_by(sid=session.previous_sid).delete()
        if not session:
            if session.sid:
                db.session.query(ServerSessionRecord).filter_by(sid=session.sid).delete()
            db.session.commit()
            response.delete_cookie(
                cookie_name,
                path=app.config["SESSION_COOKIE_PATH"],
                secure=app.config["SESSION_COOKIE_SECURE"],
                httponly=app.config["SESSION_COOKIE_HTTPONLY"],
                samesite=app.config["SESSION_COOKIE_SAMESITE"],
            )
            return
        if session.modified or session.new:
            expires_at = utc_now() + app.permanent_session_lifetime
            record = db.session.get(ServerSessionRecord, session.sid)
            if record is None:
                record = ServerSessionRecord(
                    sid=session.sid,
                    data=dict(session),
                    expires_at=expires_at,
                    user_id=session.get("user_id"),
                )
                db.session.add(record)
            else:
                record.data = dict(session)
                record.expires_at = expires_at
                record.user_id = session.get("user_id")
            db.session.commit()
        response.set_cookie(
            cookie_name,
            self._serializer(app).dumps(session.sid),
            expires=utc_now() + app.permanent_session_lifetime,
            httponly=app.config["SESSION_COOKIE_HTTPONLY"],
            secure=app.config["SESSION_COOKIE_SECURE"],
            samesite=app.config["SESSION_COOKIE_SAMESITE"],
            path=app.config["SESSION_COOKIE_PATH"],
        )


def current_user():
    if "user" not in g:
        user_id = session.get("user_id")
        g.user = db.session.get(User, int(user_id)) if user_id else None
    return g.user


def has_permission(permission):
    user = current_user()
    if not user or not user.is_active:
        return False
    return user.can(permission)


def login_required(view):
    from functools import wraps

    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user or not user.is_active:
            session.clear()
            if request.path.startswith("/api/"):
                return jsonify(error="Debes iniciar sesión."), 401
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def permission_required(permission, *, write=False):
    from functools import wraps

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            user = current_user()
            if write and user.role != "admin":
                abort(403)
            if not user.can(permission):
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def root_required(view):
    from functools import wraps

    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if current_user().role != "root":
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def revoke_user_sessions(user):
    user.session_version += 1
    db.session.execute(
        db.delete(ServerSessionRecord).where(ServerSessionRecord.user_id == user.id)
    )
    if session.get("user_id") == user.id:
        session.clear()


def enforce_session_activity():
    g.pop("user", None)
    user_id = session.get("user_id")
    if not user_id:
        return None
    user = db.session.get(User, int(user_id))
    if (
        not user
        or not user.is_active
        or user.is_deleted
        or session.get("session_version") != user.session_version
    ):
        session.clear()
        if request.path.startswith("/api/"):
            return jsonify(error="La sesión ya no es válida. Inicia sesión nuevamente."), 401
        return redirect(url_for("auth.login"))
    try:
        last_activity = datetime.fromisoformat(session.get("last_activity", ""))
    except ValueError:
        last_activity = datetime.min
    now = utc_now()
    if now - last_activity >= current_app.permanent_session_lifetime:
        session.clear()
        if request.path.startswith("/api/"):
            return jsonify(error="La sesión expiró por inactividad."), 401
        return redirect(url_for("auth.login"))
    session.permanent = True
    session["last_activity"] = now.isoformat()
    if request.endpoint not in {"auth.change_password", "auth.logout", "static"}:
        if user.must_change_password:
            if request.path.startswith("/api/"):
                return jsonify(error="Debes cambiar tu contraseña antes de continuar."), 403
            return redirect(url_for("auth.change_password"))
    return None


def client_ip() -> str:
    """Return the effective client IP for throttling/audit.

    Security model:
    - When TRUST_PROXY is disabled, ignore X-Forwarded-* completely and use the
      socket peer address (request.remote_addr).
    - When TRUST_PROXY is enabled, the app MUST run behind exactly
      TRUST_PROXY_HOPS trusted proxies that overwrite X-Forwarded-*; ProxyFix is
      applied in create_app() with the same hop count, so request.remote_addr is
      already the normalized client IP. Do NOT read X-Forwarded-For directly.
    Misconfiguration (wrong hop count / untrusted proxy) can make throttling less
    accurate; deployment must keep the proxy count exact.
    """
    remote = (request.remote_addr or "").strip() or "unknown"
    if len(remote) > 45:
        remote = remote[:45]
    return remote


def _get_or_create_attempt(ip_address, identifier):
    attempt = db.session.execute(
        db.select(LoginAttempt).where(
            LoginAttempt.ip_address == ip_address,
            LoginAttempt.identifier == identifier.lower(),
        )
    ).scalar_one_or_none()
    if attempt is None:
        attempt = LoginAttempt(
            ip_address=ip_address,
            identifier=identifier.lower(),
            failed_count=0,
            blocked_until=None,
        )
        db.session.add(attempt)
        db.session.flush()
    return attempt


def _reset_attempt(attempt):
    attempt.failed_count = 0
    attempt.blocked_until = None
    attempt.updated_at = utc_now()


def _throttle_key(scope: str, value: str) -> str:
    normalized = (value or "").strip().lower() or "unknown"
    return f"{scope}:{normalized[:200]}"


def _is_throttled(scope: str, value: str, limit: int, window_minutes: int) -> bool:
    key = _throttle_key(scope, value)
    attempt = _get_or_create_attempt("local", key)
    now = utc_now()
    if attempt.blocked_until and now < attempt.blocked_until:
        return True
    window = timedelta(minutes=window_minutes)
    if not attempt.updated_at or now - attempt.updated_at > window:
        attempt.failed_count = 0
        attempt.blocked_until = None
    attempt.failed_count += 1
    attempt.updated_at = now
    if attempt.failed_count >= limit:
        attempt.blocked_until = now + window
    db.session.commit()
    return attempt.blocked_until is not None and attempt.failed_count > limit


def is_recovery_throttled(identifier: str, ip_address: str) -> bool:
    # Generic UI response is preserved by the caller; this only limits abuse.
    by_ip = _is_throttled("recovery-ip", ip_address or "unknown", RECOVERY_IP_MAX_ATTEMPTS, RECOVERY_WINDOW_MINUTES)
    by_id = False
    identifier_clean = (identifier or "").strip().lower()
    if identifier_clean:
        by_id = _is_throttled("recovery-id", identifier_clean, RECOVERY_MAX_ATTEMPTS, RECOVERY_WINDOW_MINUTES)
    return by_ip or by_id


def hash_password_reset_token(token: str) -> str:
    secret = (current_app.config.get("SECRET_KEY") or "")
    return hashlib.sha256(f"{secret}:{token}".encode("utf-8")).hexdigest()


def verify_password_reset_token(token: str):
    token_hash = hash_password_reset_token(token)
    candidate = db.session.execute(
        db.select(PasswordResetToken).where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.used.is_(False),
        )
    ).scalar_one_or_none()
    if candidate is None:
        return None
    # Constant-time compare even though we queried by hash.
    if not hmac.compare_digest((candidate.token_hash or "").lower(), token_hash):
        return None
    if candidate.expires_at < utc_now():
        return None
    return candidate


def authenticate(identifier, password):
    ip_address = client_ip()
    identifier_clean = (identifier or "").strip().lower()

    attempt = _get_or_create_attempt(ip_address, identifier_clean)

    if attempt.blocked_until and utc_now() < attempt.blocked_until:
        return None

    user = db.session.query(User).filter(
        or_(User.email == identifier_clean, User.username == identifier_clean)
    ).first()

    if not user or not user.is_active or user.is_deleted or not check_password_hash(user.password_hash, password):
        attempt.failed_count += 1
        attempt.updated_at = utc_now()
        if attempt.failed_count >= MAX_FAILED_ATTEMPTS:
            attempt.blocked_until = utc_now() + timedelta(minutes=BLOCK_WINDOW_MINUTES)
        db.session.commit()
        return None

    _reset_attempt(attempt)
    db.session.commit()
    return user
