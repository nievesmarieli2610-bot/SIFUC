from datetime import datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import jsonify, request
from flask.sessions import SecureCookieSessionInterface
from flask_wtf.csrf import generate_csrf
from openpyxl import load_workbook

from app import create_app
from app.config import _env_int
from app.services import exports
import seed


@pytest.mark.parametrize("template", [
    "ticket.html",
    "report_print.html",
    "equipment_movements_print.html",
    "loan_certificate.html",
])
def test_print_buttons_use_csp_compatible_external_handler(template):
    template_path = Path(__file__).resolve().parents[2] / "frontend" / "templates" / template
    content = template_path.read_text(encoding="utf-8")

    assert "data-print" in content
    assert "js/print.js" in content
    assert 'onclick="window.print()"' not in content


@pytest.mark.parametrize("value", [
    "=1+1",
    "+1+1",
    "-1+1",
    "@SUM(A1:A2)",
    "\t=1+1",
    "\r=1+1",
    "\n=1+1",
    " =1+1",
])
def test_cash_xlsx_keeps_formula_prefixes_as_text(value):
    closing = SimpleNamespace(
        number="Z-TEST",
        period_start=datetime(2026, 12, 1),
        period_end=datetime(2026, 12, 2),
        counts=[],
        observations=value,
    )

    content = exports.build_cash_xlsx(
        closing,
        {"name": "Institución", "rif": "J-00000000-0"},
    )
    workbook = load_workbook(BytesIO(content), data_only=False)
    cell = workbook["Acta de cierre"]["B6"]

    assert cell.value == value.replace("\r", "\n")
    assert cell.data_type == "s"
    assert cell.quotePrefix is True


def test_cash_pdf_escapes_user_observations_before_reportlab(monkeypatch):
    closing = SimpleNamespace(
        number="Z-TEST",
        period_start=datetime(2026, 12, 1),
        period_end=datetime(2026, 12, 2),
        counts=[],
        observations='<img src="http://127.0.0.1/private">',
    )
    paragraph_texts = []
    original_paragraph = exports.Paragraph

    def capture_paragraph(text, style):
        paragraph_texts.append(text)
        return original_paragraph(text, style)

    monkeypatch.setattr(exports, "Paragraph", capture_paragraph)
    content = exports.build_cash_pdf(closing, {
        "name": "Institución",
        "rif": "J-00000000-0",
        "address": "",
        "phone": "",
    })

    assert content.startswith(b"%PDF")
    assert any("&lt;img" in text and "http://127.0.0.1/private" in text for text in paragraph_texts)


def test_trust_proxy_is_opt_in_and_applies_forwarded_headers():
    def test_application(trust_proxy):
        application = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "TRUST_PROXY": trust_proxy,
            "TRUST_PROXY_HOPS": 1,
        })
        application.session_interface = SecureCookieSessionInterface()

        @application.get("/proxy-test")
        def proxy_test():
            return jsonify(host=request.host, scheme=request.scheme, remote_addr=request.remote_addr)

        return application

    headers = {
        "X-Forwarded-For": "203.0.113.10",
        "X-Forwarded-Host": "secure.example.test",
        "X-Forwarded-Proto": "https",
    }

    trusted = test_application(True).test_client().get("/proxy-test", headers=headers)
    assert trusted.get_json() == {
        "host": "secure.example.test",
        "scheme": "https",
        "remote_addr": "203.0.113.10",
    }

    untrusted = test_application(False).test_client().get("/proxy-test", headers=headers)
    assert untrusted.get_json()["scheme"] == "http"
    assert untrusted.get_json()["remote_addr"] == "127.0.0.1"


def test_trust_proxy_rejects_nonpositive_hop_count():
    with pytest.raises(RuntimeError, match="TRUST_PROXY_HOPS"):
        create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "TRUST_PROXY": True,
            "TRUST_PROXY_HOPS": 0,
        })


def test_bad_request_page_renders_without_authenticated_user():
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
    })
    application.session_interface = SecureCookieSessionInterface()

    @application.get("/bad-request")
    def bad_request():
        from flask import abort
        abort(400, description="Solicitud inválida.")

    response = application.test_client().get("/bad-request")
    assert response.status_code == 400
    assert "Solicitud inválida" in response.get_data(as_text=True)


def test_forwarded_host_and_referrer_are_accepted_for_csrf():
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "TRUST_PROXY": True,
        "TRUST_PROXY_HOPS": 1,
    })
    application.session_interface = SecureCookieSessionInterface()
    host = "fundaprofaces.example.test"
    headers = {
        "X-Forwarded-Host": host,
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Port": "443",
        "Referer": f"https://{host}/",
        "Origin": f"https://{host}",
    }

    @application.get("/csrf-token")
    def csrf_token():
        return jsonify(token=generate_csrf())

    @application.post("/csrf-check")
    def csrf_check():
        return "", 204

    client = application.test_client()
    token_response = client.get(
        "/csrf-token",
        base_url=f"https://{host}",
        headers=headers,
    )
    token = token_response.get_json()["token"]
    response = client.post(
        "/csrf-check",
        base_url=f"https://{host}",
        headers=headers,
        data={"csrf_token": token},
    )

    assert response.status_code == 204


def test_csrf_session_error_redirects_to_login():
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
    })
    application.session_interface = SecureCookieSessionInterface()

    @application.post("/csrf-missing")
    def csrf_missing():
        return "", 204

    response = application.test_client().post("/csrf-missing")

    assert response.status_code == 302
    assert response.location.endswith("/")


@pytest.mark.parametrize("variable", [
    "TRUST_PROXY_HOPS",
    "SMTP_PORT",
    "BCV_DROP_WINDOW_DAYS",
])
def test_invalid_numeric_environment_values_are_rejected(monkeypatch, variable):
    monkeypatch.setenv(variable, "not-a-number")
    with pytest.raises(RuntimeError, match=variable):
        minimum = 1
        maximum = 65535 if variable == "SMTP_PORT" else None
        _env_int(variable, 1, minimum, maximum)


@pytest.mark.parametrize("password", ["root123", "admin123", "password", "12345678"])
def test_seed_rejects_weak_bootstrap_password(monkeypatch, password):
    monkeypatch.setenv("TEST_BOOTSTRAP_PASSWORD", password)
    with pytest.raises(RuntimeError, match="al menos 12 caracteres"):
        seed.configured_bootstrap_password("TEST_BOOTSTRAP_PASSWORD")


@pytest.mark.parametrize("password", [
    "replace-with-this-long-password",
    "PasswordPhrase-2026",
    "aaaaaaaaaaaa",
    "123456789012",
])
def test_seed_rejects_predictable_bootstrap_passwords(monkeypatch, password):
    monkeypatch.setenv("TEST_BOOTSTRAP_PASSWORD", password)
    with pytest.raises(RuntimeError, match="patrones predecibles"):
        seed.configured_bootstrap_password("TEST_BOOTSTRAP_PASSWORD")


def test_production_app_rejects_example_secret_key():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app({
            "SECRET_KEY": "replace-with-a-random-secret-at-least-32-bytes",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        })


def test_production_app_rejects_short_secret_key():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app({
            "SECRET_KEY": "short-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        })
