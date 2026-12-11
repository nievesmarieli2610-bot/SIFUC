from datetime import timedelta
import os
import secrets
import threading
import time
from decimal import Decimal

from flask import Flask, g, request
from flask_wtf.csrf import CSRFProtect, CSRFError
from flask_wtf.csrf import generate_csrf
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config
from app.models import db
from app.services.security import DatabaseSessionInterface

csrf = CSRFProtect()


def create_app(test_config=None):
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder="../../frontend/templates",
        static_folder="../../frontend/static",
    )
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY debe configurarse antes de iniciar la aplicación.")
    if not app.config.get("TESTING") and not app.config.get("DEBUG"):
        secret_key = app.config["SECRET_KEY"]
        if (
            not isinstance(secret_key, str)
            or len(secret_key.encode("utf-8")) < 32
            or secret_key.strip().lower().startswith(("replace-with-", "change-me", "changeme"))
        ):
            raise RuntimeError(
                "SECRET_KEY debe ser una clave aleatoria de al menos 32 bytes; no uses valores de ejemplo."
            )
    if app.config.get("TRUST_PROXY"):
        proxy_hops = app.config.get("TRUST_PROXY_HOPS", 1)
        if not isinstance(proxy_hops, int) or proxy_hops < 1:
            raise RuntimeError("TRUST_PROXY_HOPS debe ser un entero positivo cuando TRUST_PROXY=true.")
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=proxy_hops,
            x_proto=proxy_hops,
            x_host=proxy_hops,
            x_port=proxy_hops,
        )
    # Fail closed in production: secure cookies must be enabled behind HTTPS/TLS proxy.
    if not app.config.get("TESTING") and not app.config.get("DEBUG"):
        if not app.config.get("SESSION_COOKIE_SECURE"):
            if app.config.get("ALLOW_INSECURE_HTTP"):
                app.logger.warning(
                    "COOKIE_SECURE=false permitido por ALLOW_INSECURE_HTTP=true (solo simulación local HTTP)."
                )
            else:
                raise RuntimeError(
                    "COOKIE_SECURE=true es obligatorio fuera de pruebas/depuración "
                    "(usa ALLOW_INSECURE_HTTP=true solo para simulación local HTTP)."
                )
        if not app.config.get("TRUST_PROXY"):
            app.logger.warning(
                "TRUST_PROXY está deshabilitado; request.remote_addr usará la IP directa. "
                "Habilítalo solo detrás de un proxy TLS confiable con TRUST_PROXY_HOPS correcto."
            )
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=15)
    app.config.setdefault("SESSION_REFRESH_EACH_REQUEST", True)

    db.init_app(app)
    csrf.init_app(app)
    app.session_interface = DatabaseSessionInterface()

    from app.blueprints.auth import auth
    from app.blueprints.main import main
    from app.blueprints.api import api
    from app.blueprints.administration import administration

    app.register_blueprint(auth)
    app.register_blueprint(main)
    app.register_blueprint(api)
    app.register_blueprint(administration)

    app.jinja_env.filters["money"] = lambda value: f"{Decimal(value or 0):,.2f}"
    app.jinja_env.filters["bs"] = lambda value: f"{Decimal(value or 0):,.2f}"
    app.jinja_env.filters["cents"] = lambda value: int(Decimal(value or 0) * 100)

    @app.before_request
    def set_csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    @app.before_request
    def enforce_idle_timeout():
        from app.services.security import enforce_session_activity
        return enforce_session_activity()

    @app.context_processor
    def inject_template_context():
        from app.services.security import current_user, has_permission
        from app.services.bcv_service import current_rate, is_rate_blocked_today
        user = current_user()
        rate = current_rate() if user else None
        return {
            "current_user": user,
            "role": user.role if user else None,
            "role_label": "Supervisor / Auditor" if user and user.role == "root" else "Operador",
            "is_root": bool(user and user.role == "root"),
            "is_admin": bool(user and user.role == "admin"),
            "can": has_permission,
            "session_timeout_ms": 900_000,
            "rate": rate or Decimal("0.0000"),
            "rate_available": rate is not None,
            "bcv_rate_blocked": is_rate_blocked_today() if user else False,
            "csrf_token": generate_csrf,
            "csp_nonce": lambda: getattr(g, "csp_nonce", ""),
        }

    @app.errorhandler(403)
    def forbidden(_error):
        from flask import render_template
        return render_template("forbidden.html"), 403

    @app.errorhandler(400)
    def bad_request(error):
        from flask import jsonify, request, render_template
        description = getattr(error, "description", "Solicitud inválida.")
        if request.path.startswith("/api/"):
            return jsonify(error=description), 400
        return render_template("bad_request.html", message=description), 400

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        from flask import flash, redirect, url_for
        flash("La sesión expiró o no se pudo validar. Recarga la página e inténtalo nuevamente.", "error")
        return redirect(url_for("auth.login"))

    if not app.config.get("TESTING") and app.config.get("BCV_SYNC_ON_READ", False):
        def bcv_worker():
            try:
                with app.app_context():
                    from app.services.bcv_service import update_official_rate
                    update_official_rate(None)
            except Exception:
                app.logger.exception("Fallo inicial de sincronización BCV")
            while True:
                time.sleep(600)
                try:
                    with app.app_context():
                        from app.services.bcv_service import update_official_rate
                        update_official_rate(None)
                except Exception:
                    app.logger.exception("Fallo periódico de sincronización BCV")

        threading.Thread(target=bcv_worker, name="fundaprofaces-bcv-sync", daemon=True).start()

    @app.errorhandler(ValueError)
    def invalid_input(error):
        from flask import jsonify, request
        if request.path.startswith("/api/"):
            return jsonify(error=str(error)), 400
        return str(error), 400

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if app.config.get("SESSION_COOKIE_SECURE"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        nonce = getattr(g, "csp_nonce", "")
        script_src = f"'self' 'nonce-{nonce}'" if nonce else "'self'"
        # Scripts are nonce-locked. Style elements use nonce; style attributes are
        # allowed for legacy/JS-driven UI (e.g. progress widths) without enabling
        # inline scripts. Move remaining style attributes to classes over time.
        style_elem = f"'self' 'nonce-{nonce}' https://fonts.googleapis.com"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            f"script-src {script_src}; "
            f"style-src-elem {style_elem}; "
            "style-src-attr 'unsafe-inline'; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    # Optional background BCV sync: one thread per process, never in tests.
    # Avoid enabling with multiple gunicorn workers; prefer an external scheduler/cron.
    if (
        not app.config.get("TESTING")
        and app.config.get("BCV_BACKGROUND_SYNC", False)
        and (os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug)
    ):
        started = False
        lock = getattr(app, "_bcv_sync_lock", None)
        if lock is None:
            lock = threading.Lock()
            app._bcv_sync_lock = lock
        with lock:
            if not getattr(app, "_bcv_sync_started", False):
                app._bcv_sync_started = True
                started = True

        def bcv_worker():
            try:
                with app.app_context():
                    from app.services.bcv_service import update_official_rate
                    update_official_rate(None)
            except Exception:
                app.logger.exception("Fallo inicial de sincronización BCV")
            while True:
                time.sleep(600)
                try:
                    with app.app_context():
                        from app.services.bcv_service import update_official_rate
                        update_official_rate(None)
                except Exception:
                    app.logger.exception("Fallo periódico de sincronización BCV")

        if started:
            threading.Thread(target=bcv_worker, name="fundaprofaces-bcv-sync", daemon=True).start()

    return app
