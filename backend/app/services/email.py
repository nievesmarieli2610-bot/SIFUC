import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit

from flask import current_app, url_for


class EmailDeliveryError(Exception):
    pass


def send_password_reset_email(recipient, token):
    config = current_app.config
    smtp_host = config.get("SMTP_HOST", "").strip()
    smtp_from = config.get("SMTP_FROM", "").strip()
    smtp_username = config.get("SMTP_USERNAME", "").strip()
    smtp_password = config.get("SMTP_PASSWORD", "")
    public_base_url = config.get("PUBLIC_BASE_URL", "").strip().rstrip("/")

    try:
        parsed_url = urlsplit(public_base_url)
    except ValueError as error:
        raise EmailDeliveryError("La URL pública de recuperación no es válida.") from error
    if (
        not smtp_host
        or not smtp_from
        or parsed_url.scheme != "https"
        or not parsed_url.hostname
        or parsed_url.username
        or parsed_url.password
        or parsed_url.path not in ("", "/")
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise EmailDeliveryError("El envío de recuperación no está configurado.")
    if smtp_username and not smtp_password:
        raise EmailDeliveryError("Falta la contraseña del servidor de correo.")

    try:
        reset_url = f"{public_base_url}{url_for('auth.reset', token=token)}"
        message = EmailMessage()
        message["Subject"] = "Restablecimiento de contraseña"
        message["From"] = smtp_from
        message["To"] = recipient
        message.set_content(
            "Se solicitó restablecer la contraseña de tu cuenta.\n\n"
            f"Abre este enlace para continuar: {reset_url}\n\n"
            "El enlace vence en una hora. Si no solicitaste este cambio, ignora "
            "este mensaje."
        )
        with smtplib.SMTP(smtp_host, config["SMTP_PORT"], timeout=10) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            if smtp_username:
                smtp.login(smtp_username, smtp_password)
            refused = smtp.send_message(message)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
    except (OSError, smtplib.SMTPException, ssl.SSLError, ValueError) as error:
        raise EmailDeliveryError("No se pudo enviar el correo de recuperación.") from error
