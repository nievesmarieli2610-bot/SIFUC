from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import re
import threading
import time
from typing import cast

import requests
from bs4 import BeautifulSoup
from flask import current_app

from app.models import ExchangeRate, ProductPresentation, db
from app.services.audit import record_event
from app.services.common import FOUR_PLACES, business_today, utc_now
from app.services.validators import bolivar_price

_last_attempt: tuple[date, float] | None = None
_attempt_lock = threading.Lock()

BCV_URL = "https://www.bcv.org.ve/"
OFFICIAL_RATE_MIRROR_URL = "https://ve.dolarapi.com/v1/dolares/oficial"


@dataclass(frozen=True)
class RateSyncResult:
    rate: Decimal | None
    source: str | None
    source_date: date | None
    blocked: bool
    error: str | None = None


class RateBlockedError(ValueError):
    pass


def _decimal_rate(value: object) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        rate = Decimal(str(value)).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)
    except (ArithmeticError, InvalidOperation, ValueError):
        return None
    return rate if rate.is_finite() and Decimal("1") < rate < Decimal("100000") else None


def parse_official_rate(html: str) -> Decimal | None:
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one("#dolar strong, #dolar .view-content, #dolar .field-content, #dolar")
    if node is None:
        return None
    text = node.get_text(" ", strip=True)
    match = re.search(
        r"(?<!\d)(\d{1,3}(?:\.\d{3})+|\d+)[,.](\d{2,8})(?!\d)",
        text,
    )
    if not match:
        return None
    whole, fraction = match.groups()
    if "," in text[match.start():match.end()]:
        whole = whole.replace(".", "")
    rate = _decimal_rate(f"{whole}.{fraction}")
    return rate


def _official_page_date(html: str) -> date | None:
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one("#dolar [property='dc:date'][content]")
    raw_date = node.get("content") if node else None
    if not isinstance(raw_date, str) or not raw_date:
        return business_today()
    try:
        return datetime.fromisoformat(raw_date).date()
    except ValueError:
        return None


def _parse_official_mirror(text: str) -> tuple[Decimal | None, date | None, str | None]:
    try:
        raw_payload: object = json.loads(text, parse_float=Decimal, parse_int=Decimal)
    except (json.JSONDecodeError, TypeError):
        return None, None, "la respuesta JSON no es válida"
    if not isinstance(raw_payload, dict):
        return None, None, "la respuesta JSON no es válida"
    payload = cast(dict[str, object], raw_payload)
    if str(payload.get("moneda", "")).upper() != "USD":
        return None, None, "la respuesta no corresponde a USD"
    if str(payload.get("fuente", "")).lower() != "oficial":
        return None, None, "la fuente secundaria no identifica la tasa como oficial"
    rate = _decimal_rate(payload.get("promedio"))
    if rate is None:
        return None, None, "la fuente secundaria no publicó una tasa USD válida"
    updated = payload.get("fechaActualizacion")
    try:
        source_date = datetime.fromisoformat(str(updated).replace("Z", "+00:00")).date()
    except ValueError:
        return None, None, "la fuente secundaria no publicó una fecha válida"
    age = (business_today() - source_date).days
    if age < 0 or age > 2:
        return None, None, f"el último dato oficial disponible es del {source_date.isoformat()} y está desactualizado"
    return rate, source_date, None


def _request_error(error: requests.RequestException) -> str:
    if isinstance(error, requests.exceptions.SSLError):
        return "falló la validación TLS del certificado"
    if isinstance(error, requests.Timeout):
        return "se agotó el tiempo de espera"
    if isinstance(error, requests.HTTPError):
        status = error.response.status_code if error.response is not None else "desconocido"
        return f"el servidor respondió HTTP {status}"
    if isinstance(error, requests.ConnectionError):
        return "no se pudo establecer conexión"
    return f"error de red ({type(error).__name__})"


def _latest_rate():
    row = db.session.scalar(
        db.select(ExchangeRate)
        .order_by(ExchangeRate.date.desc(), ExchangeRate.created_at.desc(), ExchangeRate.id.desc())
        .limit(1)
    )
    if row is None or row.status != "active" or is_rate_blocked(row.date):
        return None
    return row.usd_to_ves


def _manual_rate_for_day(day):
    return db.session.scalar(
        db.select(ExchangeRate)
        .where(
            ExchangeRate.date == day,
            ExchangeRate.source == "manual_override",
            ExchangeRate.status == "active",
            ExchangeRate.user_id.is_not(None),
        )
        .order_by(ExchangeRate.created_at.desc(), ExchangeRate.id.desc())
        .limit(1)
    )


def is_rate_blocked(day):
    latest_block = db.session.scalar(
        db.select(ExchangeRate)
        .where(ExchangeRate.date == day, ExchangeRate.status == "blocked_drop")
        .order_by(ExchangeRate.created_at.desc(), ExchangeRate.id.desc())
        .limit(1)
    )
    manual = _manual_rate_for_day(day)
    return latest_block is not None and (
        manual is None or (manual.created_at, manual.id) <= (latest_block.created_at, latest_block.id)
    )


def is_rate_blocked_today():
    return is_rate_blocked(business_today())


def _manual_rate_today():
    manual = _manual_rate_for_day(business_today())
    return manual if manual is not None and not is_rate_blocked_today() else None


def effective_rate_for_day(day):
    manual = _manual_rate_for_day(day)
    if manual is not None and not is_rate_blocked(day):
        return manual.usd_to_ves
    if is_rate_blocked(day):
        return None
    row = db.session.scalar(
        db.select(ExchangeRate)
        .where(ExchangeRate.date == day)
        .order_by(ExchangeRate.created_at.desc(), ExchangeRate.id.desc())
        .limit(1)
    )
    return row.usd_to_ves if row and row.status == "active" else None


def require_report_rates_available(start_day, end_day):
    blocked_days = db.session.scalars(
        db.select(ExchangeRate.date)
        .where(
            ExchangeRate.date >= start_day,
            ExchangeRate.date <= end_day,
            ExchangeRate.status == "blocked_drop",
        )
        .distinct()
    ).all()
    for day in blocked_days:
        if is_rate_blocked(day):
            raise RateBlockedError(
                f"El reporte no puede generarse: la tasa del {day.isoformat()} "
                "está bloqueada por una caída y no tiene una autorización manual posterior."
            )


def _refresh_presentation_price_snapshots(rate: Decimal) -> None:
    presentations = db.session.scalars(
        db.select(ProductPresentation)
        .where(ProductPresentation.is_active.is_(True), ProductPresentation.price_usd.is_not(None))
        .with_for_update()
    ).all()
    for presentation in presentations:
        presentation.price_ves_snapshot = bolivar_price(presentation.price_usd, rate)


def current_rate(*, allow_sync: bool = False):
    """Return the effective rate for business logic.

    Network sync is opt-in (allow_sync) so normal page/API reads do not block on BCV.
    Use sync_official_rate()/update_official_rate() from an explicit admin action or
    a controlled background job.
    """
    if allow_sync and current_app.config.get("BCV_SYNC_ON_READ", False):
        try:
            update_official_rate(None)
        except Exception:
            current_app.logger.exception("BCV sync on read failed; serving cached rate.")
    today = business_today()
    effective_rate = effective_rate_for_day(today)
    if effective_rate is not None:
        return effective_rate
    if is_rate_blocked_today():
        return None
    return _latest_rate()


def sync_official_rate(actor_id: int | None = None, *, force: bool = False) -> RateSyncResult:
    global _last_attempt
    today = business_today()
    now = time.monotonic()
    with _attempt_lock:
        if (
            not force
            and _last_attempt
            and _last_attempt[0] == today
            and now - _last_attempt[1] < timedelta(minutes=10).total_seconds()
        ):
            return RateSyncResult(None, None, None, is_rate_blocked_today(), "La sincronización automática se intentó hace menos de 10 minutos.")
        _last_attempt = (today, now)
    headers = {"User-Agent": "Fundaprofaces/3.0 (BCV rate retrieval)"}
    failures: list[str] = []
    sources = (
        ("BCV oficial", BCV_URL, "html"),
        ("DolarAPI (tasa oficial BCV)", OFFICIAL_RATE_MIRROR_URL, "json"),
    )
    selected: tuple[Decimal, str, date] | None = None
    for source_name, source_url, response_type in sources:
        try:
            response = requests.get(
                source_url,
                timeout=(3.05, 6),
                headers=headers,
                allow_redirects=False,
            )
            response.raise_for_status()
        except requests.RequestException as error:
            failures.append(f"{source_name}: {_request_error(error)}")
            continue
        if response_type == "html":
            rate = parse_official_rate(response.text)
            source_date = _official_page_date(response.text) if rate is not None else None
            if source_date is not None and (source_date < today - timedelta(days=3) or source_date > today + timedelta(days=3)):
                rate = None
                failures.append(f"{source_name}: la fecha de la tasa está fuera del rango esperado")
            elif rate is None:
                failures.append(f"{source_name}: la respuesta no contiene una tasa USD reconocible")
            elif source_date is None:
                failures.append(f"{source_name}: la respuesta contiene una fecha de tasa inválida")
        else:
            rate, source_date, error = _parse_official_mirror(response.text)
            if error:
                failures.append(f"{source_name}: {error}")
        if rate is not None and source_date is not None:
            selected = (rate, source_name, source_date)
            break
    if selected is None:
        error = "No se pudo obtener una tasa BCV válida. " + "; ".join(failures)
        record_event("tasas", "sincronizacion_bcv_fallida", error[:500], actor=actor_id)
        db.session.commit()
        return RateSyncResult(None, None, None, is_rate_blocked_today(), error)
    rate, source_name, source_date = selected
    try:
        latest_bcv = db.session.scalar(
            db.select(ExchangeRate)
            .where(ExchangeRate.source == "bcv_api")
            .order_by(ExchangeRate.date.desc(), ExchangeRate.created_at.desc(), ExchangeRate.id.desc())
            .limit(1)
        )
        if latest_bcv and latest_bcv.usd_to_ves == rate:
            return RateSyncResult(rate, source_name, source_date, is_rate_blocked_today())
        window_days = max(1, int(current_app.config.get("BCV_DROP_WINDOW_DAYS", 7)))
        previous_max = db.session.scalar(
            db.select(db.func.max(ExchangeRate.usd_to_ves)).where(
                ExchangeRate.date >= today - timedelta(days=window_days),
                ExchangeRate.date < today,
                ExchangeRate.status == "active",
            )
        )
        existing_block = is_rate_blocked_today()
        blocked = existing_block or (previous_max is not None and rate < previous_max)
        row = ExchangeRate(
            date=today,
            usd_to_ves=rate,
            source="bcv_api",
            status="blocked_drop" if blocked else "active",
            user_id=actor_id,
            observed_at=utc_now(),
            created_at=utc_now(),
        )
        db.session.add(row)
        if not blocked and _manual_rate_today() is None:
            _refresh_presentation_price_snapshots(rate)
        action = "tasa_bcv_bloqueada_por_caida" if blocked else "tasa_bcv_actualizada"
        detail = f"{source_name} · fecha de fuente {source_date} · {rate} Bs/USD"
        if blocked:
            detail += f" · máximo previo {previous_max} · ventana {window_days} días"
        record_event("tasas", action, detail, actor=actor_id)
        db.session.commit()
        return RateSyncResult(rate, source_name, source_date, is_rate_blocked_today())
    except Exception:
        db.session.rollback()
        raise


def update_official_rate(actor_id: int | None = None, *, force: bool = False) -> Decimal | None:
    return sync_official_rate(actor_id, force=force).rate


def set_manual_rate(day, raw_rate, actor_id):
    if not actor_id:
        raise ValueError("El usuario que autoriza la tasa manual es obligatorio.")
    if isinstance(raw_rate, float):
        raise ValueError("La tasa debe recibirse como texto decimal, no como float.")
    if day != business_today():
        raise ValueError("El ajuste manual solo puede registrarse para la fecha actual.")
    try:
        rate = Decimal(str(raw_rate).strip()).quantize(FOUR_PLACES)
    except (ArithmeticError, ValueError):
        raise ValueError("La tasa debe ser un número válido.") from None
    if not rate.is_finite() or rate <= 0 or rate >= Decimal("100000"):
        raise ValueError("La tasa debe ser mayor que cero y menor que 100000.")
    row = ExchangeRate(
        date=day,
        usd_to_ves=rate,
        source="manual_override",
        status="active",
        user_id=actor_id,
        observed_at=utc_now(),
        created_at=utc_now(),
    )
    try:
        db.session.add(row)
        _refresh_presentation_price_snapshots(rate)
        record_event(
            "tasas",
            "tasa_manual_actualizada",
            f"manual_override · {rate} Bs/USD · autorizado por usuario {actor_id}",
            actor=actor_id,
        )
        db.session.commit()
        return rate
    except Exception:
        db.session.rollback()
        raise
