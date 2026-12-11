from datetime import datetime, timedelta
import secrets

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from sqlalchemy import or_
from werkzeug.security import generate_password_hash

from app.models import LoginAttempt, PasswordResetToken, User, db
from app.services.audit import record_event
from app.services.common import utc_now
from app.services.email import EmailDeliveryError, send_password_reset_email
from app.services.security import (
    authenticate,
    client_ip,
    hash_password_reset_token,
    is_recovery_throttled,
    revoke_user_sessions,
    verify_password_reset_token,
)

auth = Blueprint("auth", __name__)

RECOVERY_GENERIC_MESSAGE = (
    "Si la cuenta existe y está activa, se enviarán instrucciones al correo "
    "registrado cuando el servicio esté disponible."
)


@auth.route("/", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        user = db.session.get(User, int(session["user_id"]))
        if user and user.must_change_password:
            return redirect(url_for("auth.change_password"))
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        identifier = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        ip_address = client_ip()
        attempt = db.session.execute(
            db.select(LoginAttempt).where(
                LoginAttempt.ip_address == ip_address,
                LoginAttempt.identifier == identifier.lower(),
            )
        ).scalar_one_or_none()
        if attempt and attempt.blocked_until and utc_now() < attempt.blocked_until:
            record_event("sesion", "inicio_sesion_bloqueado", f"Identificador: {identifier[:254]} · IP: {ip_address}")
            db.session.commit()
            flash("Demasiados intentos fallidos. Intenta nuevamente en 15 minutos.", "error")
            return render_template("login.html"), 403
        user = authenticate(identifier, password)
        if user is None:
            record_event("sesion", "inicio_sesion_fallido", f"Identificador: {identifier[:254]}")
            db.session.commit()
            flash("Credenciales incorrectas o cuenta inactiva.", "error")
            return render_template("login.html"), 401
        session.clear()
        session.rotate()
        session.permanent = True
        session["user_id"] = user.id
        session["username"] = user.username
        session["role"] = user.role
        session["session_version"] = user.session_version
        session["last_activity"] = datetime.utcnow().isoformat()
        record_event("sesion", "inicio_sesion", f"Acceso como {user.role}", actor=user.id)
        db.session.commit()
        if user.must_change_password:
            return redirect(url_for("auth.change_password"))
        return redirect(url_for("main.dashboard"))
    return render_template("login.html")


@auth.route("/cambiar-clave", methods=["GET", "POST"])
def change_password():
    user_id = session.get("user_id")
    user = db.session.get(User, int(user_id)) if user_id else None
    if not user or not user.is_active or user.is_deleted:
        session.clear()
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("confirmation", "")
        if len(password) < 8:
            flash("La contraseña debe tener al menos 8 caracteres.", "error")
        elif password != confirmation:
            flash("Las contraseñas no coinciden.", "error")
        else:
            user.password_hash = generate_password_hash(password)
            user.must_change_password = False
            user.updated_at = utc_now()
            revoke_user_sessions(user)
            record_event("usuarios", "clave_actualizada", "Cambio obligatorio de contraseña completado", actor=user.id)
            db.session.commit()
            session.clear()
            flash("Contraseña actualizada correctamente.", "success")
            return redirect(url_for("auth.login"))
    return render_template("change_password.html", must_change=user.must_change_password)


@auth.post("/salir")
def logout():
    user_id = session.get("user_id")
    if user_id:
        record_event("sesion", "cierre_sesion", "Cierre de sesión solicitado", actor=user_id)
        db.session.commit()
    session.clear()
    return redirect(url_for("auth.login"))


@auth.route("/recuperar", methods=["GET", "POST"])
def recover():
    if request.method == "POST":
        identifier = (request.form.get("identifier") or "").strip().lower()
        ip_address = client_ip()
        throttled = is_recovery_throttled(identifier, ip_address)
        user = None
        if not throttled:
            user = db.session.query(User).filter(
                or_(User.email == identifier, User.username == identifier)
            ).first()
        if not throttled and user and user.is_active and not user.is_deleted:
            token = secrets.token_urlsafe(32)
            token_hash = hash_password_reset_token(token)
            expires_at = utc_now() + timedelta(hours=1)
            db.session.query(PasswordResetToken).filter_by(user_id=user.id, used=False).update({"used": True})
            db.session.add(PasswordResetToken(
                user_id=user.id,
                token_hash=token_hash,
                expires_at=expires_at,
                used=False,
            ))
            record_event("usuarios", "recuperar_clave_solicitado", f"usuario {user.username}", actor=user.id)
            db.session.commit()
            try:
                send_password_reset_email(user.email, token)
            except EmailDeliveryError:
                # Invalidate the unused token when delivery fails; never expose details.
                db.session.query(PasswordResetToken).filter_by(
                    user_id=user.id,
                    token_hash=token_hash,
                    used=False,
                ).update({"used": True})
                db.session.commit()
                current_app.logger.exception("No se pudo entregar un correo de recuperación.")
        elif throttled:
            record_event("usuarios", "recuperar_clave_limitada", f"IP: {ip_address}")
            db.session.commit()
        # Always generic response to avoid account enumeration / abuse signal.
        flash(RECOVERY_GENERIC_MESSAGE, "info")
    return render_template("recover.html")


@auth.route("/restablecer/<token>", methods=["GET", "POST"])
def reset(token):
    try:
        reset_token = verify_password_reset_token(token)
        if reset_token is None:
            flash("El enlace de recuperación es inválido o ha expirado.", "error")
            return redirect(url_for("auth.recover"))
        user = db.session.get(User, reset_token.user_id)
        if not user or not user.is_active or user.is_deleted:
            flash("El enlace de recuperación es inválido o ha expirado.", "error")
            return redirect(url_for("auth.recover"))

        if request.method == "POST":
            password = request.form.get("password", "")
            confirmation = request.form.get("confirmation", "")
            if len(password) < 8:
                flash("La contraseña debe tener al menos 8 caracteres.", "error")
            elif password != confirmation:
                flash("Las contraseñas no coinciden.", "error")
            else:
                user.password_hash = generate_password_hash(password)
                user.must_change_password = False
                user.updated_at = utc_now()
                reset_token.used = True
                # Invalidate any other outstanding tokens for the user.
                db.session.query(PasswordResetToken).filter(
                    PasswordResetToken.user_id == user.id,
                    PasswordResetToken.used.is_(False),
                    PasswordResetToken.id != reset_token.id,
                ).update({"used": True})
                revoke_user_sessions(user)
                record_event("usuarios", "clave_restablecida", f"usuario {user.username}", actor=user.id)
                db.session.commit()
                flash("Contraseña restablecida correctamente. Inicia sesión.", "success")
                return redirect(url_for("auth.login"))
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al restablecer contraseña.")
        flash("No se pudo restablecer la contraseña. Solicita un nuevo enlace.", "error")
        return redirect(url_for("auth.recover"))
    return render_template("reset.html", token=token)
