import os


def _env_int(name, default, minimum, maximum=None):
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"{name} debe ser un entero válido.") from error
    if value < minimum or (maximum is not None and value > maximum):
        range_text = f"{minimum} a {maximum}" if maximum is not None else f"como mínimo {minimum}"
        raise RuntimeError(f"{name} debe estar entre {range_text}.")
    return value


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 1800}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() == "true"
    SESSION_COOKIE_NAME = "fundaprofaces_session"
    SESSION_COOKIE_PATH = "/"
    # TLS proxy: set TRUST_PROXY=true and TRUST_PROXY_HOPS to the exact proxy count.
    # Do not enable TRUST_PROXY unless the app is behind that trusted proxy.
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "false").lower() == "true"
    TRUST_PROXY_HOPS = _env_int("TRUST_PROXY_HOPS", 1, 1)
    SESSION_PERMANENT = True
    SESSION_REFRESH_EACH_REQUEST = True
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = _env_int("SMTP_PORT", 587, 1, 65535)
    SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "").strip()
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM", "").strip()
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip()
    WTF_CSRF_TIME_LIMIT = 3600
    JSON_SORT_KEYS = False
    TIMEZONE = os.environ.get("TIMEZONE", "America/Caracas")
    BCV_DROP_WINDOW_DAYS = _env_int("BCV_DROP_WINDOW_DAYS", 7, 1)
    BCV_SYNC_ON_READ = os.environ.get("BCV_SYNC_ON_READ", "false").lower() == "true"
    BCV_BACKGROUND_SYNC = os.environ.get("BCV_BACKGROUND_SYNC", "false").lower() == "true"
    # ONLY for local HTTP production-simulation. Never enable on a real deployment.
    ALLOW_INSECURE_HTTP = os.environ.get("ALLOW_INSECURE_HTTP", "false").lower() == "true"
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024
