from datetime import datetime, timedelta

from flask import Blueprint, abort, jsonify, request, session, url_for

from app.services.bcv_service import is_rate_blocked_today, set_manual_rate, sync_official_rate
from app.services.common import business_midnight_utc, business_today
from app.services.cash import cash_overview, confirm_closing, save_draft
from app.services.catalog import archive_product, save_product, adjust_stock
from app.services.inventory_catalog import (
    assign_product_barcode,
    create_product_presentation,
    create_supplier,
    link_supplier_product,
)
from app.services.expenses import create_expense, create_shrinkage, list_expenses, list_shrinkages
from app.services.imports import confirm_excel, list_preview, preview_excel
from app.services.purchases import create_purchase
from app.services.sales import (
    add_invoice_payment,
    create_invoice,
    list_payment_follow_up,
    mark_invoice_called,
    record_invoice_payment_refund,
    validate_invoice_payment,
    void_invoice,
)
from app.services.loans import (
    create_equipment,
    create_loan,
    list_equipment,
    list_loans,
    return_loan,
)
from app.services.security import current_user, login_required, permission_required, root_required

api = Blueprint("api", __name__, url_prefix="/api")


def json_response(data, status=200):
    from datetime import date, datetime
    from decimal import Decimal

    def convert(value):
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        if isinstance(value, list):
            return [convert(item) for item in value]
        if isinstance(value, dict):
            return {key: convert(item) for key, item in value.items()}
        return value

    return jsonify(convert(data)), status


def payload():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ValueError("El cuerpo de la solicitud debe ser un objeto JSON.")
    return body


@api.post("/actividad")
@login_required
def keep_session_alive():
    return "", 204


@api.post("/facturas")
@permission_required("facturacion", write=True)
def post_invoice():
    invoice, stock_updates = create_invoice(payload(), actor_id=session["user_id"])
    return json_response({
        "number": invoice.number,
        "ticket_url": url_for("main.ticket_by_number", invoice_number=invoice.number),
        "stock_updates": stock_updates,
    }, 201)


@api.post("/facturas/<invoice_number>/anular")
@permission_required("facturacion", write=True)
def post_void_invoice(invoice_number):
    invoice = void_invoice(invoice_number, payload().get("reason"), actor_id=session["user_id"])
    return json_response({"number": invoice["number"], "status": invoice["status"]})


@api.post("/reembolsos/<int:reversal_id>")
@permission_required("caja", write=True)
def post_invoice_payment_refund(reversal_id):
    refund = record_invoice_payment_refund(
        reversal_id,
        payload(),
        actor_id=session["user_id"],
    )
    return json_response(refund, 201)


@api.get("/facturas/seguimiento-pagos")
@permission_required("facturacion")
def get_payment_follow_up():
    return json_response(list_payment_follow_up())


@api.post("/facturas/<invoice_number>/pagos")
@permission_required("facturacion", write=True)
def post_invoice_payment(invoice_number):
    try:
        payment, invoice = add_invoice_payment(invoice_number, payload(), session["user_id"])
    except LookupError as error:
        return jsonify(error=str(error)), 404
    return json_response({
        "payment_id": payment.id,
        "validation_status": payment.validation_status,
        "invoice": invoice,
    }, 201)


@api.post("/pagos/<int:payment_id>/validar")
@permission_required("facturacion", write=True)
def post_validate_payment(payment_id):
    body = payload()
    accepted = body.get("accepted")
    if not isinstance(accepted, bool):
        raise ValueError("Indica si el Pago Móvil fue validado o rechazado.")
    try:
        result = validate_invoice_payment(payment_id, accepted, session["user_id"])
    except LookupError as error:
        return jsonify(error=str(error)), 404
    return json_response(result)


@api.post("/facturas/<invoice_number>/llamada")
@permission_required("facturacion", write=True)
def post_invoice_call(invoice_number):
    try:
        result = mark_invoice_called(invoice_number, session["user_id"])
    except LookupError as error:
        return jsonify(error=str(error)), 404
    return json_response(result)


@api.post("/equipos-prestables")
@permission_required("prestamos", write=True)
def post_loanable_equipment():
    return json_response(create_equipment(payload(), session["user_id"]), 201)


@api.get("/prestamos/inventario")
@permission_required("prestamos")
def get_equipment_inventory():
    date_from_raw = request.args.get("desde", "").strip()
    date_to_raw = request.args.get("hasta", "").strip()
    try:
        date_from = datetime.strptime(date_from_raw, "%Y-%m-%d") if date_from_raw else None
        date_to = datetime.strptime(date_to_raw, "%Y-%m-%d") + timedelta(days=1) if date_to_raw else None
    except ValueError:
        return jsonify(error="Las fechas deben tener formato AAAA-MM-DD."), 400
    if date_from and date_to and date_from >= date_to:
        return jsonify(error="El rango de fechas no es válido."), 400
    filters = {
        "state": request.args.get("estado") or None,
        "availability": request.args.get("disponibilidad") or None,
        "location": request.args.get("lugar") or None,
        "search": request.args.get("q") or None,
        "date_from": date_from,
        "date_to": date_to,
    }
    available_equipment = list_equipment(availability="DISPONIBLE")
    return json_response({
        "equipment": list_equipment(**filters),
        "available_equipment": [
            {key: item[key] for key in ("id", "code", "name")}
            for item in available_equipment
        ],
        "loans": list_loans(**filters),
    })


@api.post("/prestamos")
@permission_required("prestamos", write=True)
def post_equipment_loan():
    try:
        loan = create_loan(payload(), session["user_id"])
    except LookupError as error:
        return jsonify(error=str(error)), 404
    return json_response(loan, 201)


@api.post("/prestamos/<int:loan_id>/devolucion")
@permission_required("prestamos", write=True)
def post_equipment_return(loan_id):
    try:
        loan = return_loan(loan_id, payload(), session["user_id"])
    except LookupError as error:
        return jsonify(error=str(error)), 404
    return json_response(loan)


@api.post("/importaciones/preview")
@permission_required("productos", write=True)
def preview_import():
    batch = preview_excel(request.files.get("file"), session["user_id"])
    return json_response(list_preview(batch.id), 201)


@api.get("/importaciones/<int:batch_id>")
@permission_required("productos")
def get_import_preview(batch_id):
    return json_response(list_preview(batch_id))


@api.post("/importaciones/<int:batch_id>/confirmar")
@permission_required("productos", write=True)
def confirm_import(batch_id):
    batch = confirm_excel(batch_id, session["user_id"])
    return json_response({"id": batch.id, "status": batch.status, "applied_at": batch.applied_at})


@api.post("/productos")
@permission_required("productos", write=True)
def post_product():
    return json_response(save_product(payload(), session["user_id"]), 201)


@api.post("/proveedores")
@permission_required("compras", write=True)
def post_supplier():
    supplier = create_supplier(payload(), session["user_id"])
    return json_response({"id": supplier.id, "name": supplier.name}, 201)


@api.post("/proveedores/<int:supplier_id>/productos")
@permission_required("compras", write=True)
def post_supplier_product(supplier_id):
    body = payload()
    link = link_supplier_product(
        supplier_id,
        str(body.get("product_code") or "").strip(),
        body.get("supplier_code"),
        session["user_id"],
    )
    return json_response({
        "supplier_id": link.supplier_id,
        "product_code": link.product_code,
        "supplier_code": link.supplier_code,
    }, 201)


@api.post("/productos/<code>/presentaciones")
@permission_required("productos", write=True)
def post_product_presentation(code):
    presentation = create_product_presentation(code, payload(), session["user_id"])
    return json_response({
        "id": presentation.id,
        "product_code": presentation.product_code,
        "name": presentation.name,
        "conversion_factor": presentation.conversion_factor,
        "cost_usd": presentation.cost_usd,
        "pricing_mode": presentation.pricing_mode,
        "margin_percent": presentation.margin_percent,
        "price_usd": presentation.price_usd,
        "price_ves_snapshot": presentation.price_ves_snapshot,
    }, 201)


@api.post("/productos/<code>/codigos-barras")
@permission_required("productos", write=True)
def post_product_barcode(code):
    body = payload()
    barcode = assign_product_barcode(
        code,
        body.get("barcode"),
        session["user_id"],
        presentation_id=body.get("presentation_id"),
    )
    return json_response({
        "id": barcode.id,
        "barcode": barcode.barcode,
        "product_code": barcode.product_code,
        "presentation_id": barcode.presentation_id,
    }, 201)


@api.put("/productos/<code>")
@permission_required("productos", write=True)
def put_product(code):
    return json_response(save_product(payload(), session["user_id"], code=code))


@api.delete("/productos/<code>")
@permission_required("productos", write=True)
def delete_product(code):
    archive_product(code, session["user_id"])
    return "", 204


@api.post("/inventario/ajustes")
@permission_required("productos", write=True)
def post_adjustment():
    return json_response(adjust_stock(payload(), session["user_id"]))


@api.post("/mermas")
@permission_required("egresos", write=True)
def post_shrinkage():
    return json_response(create_shrinkage(payload(), session["user_id"]))


@api.post("/compras")
@permission_required("compras", write=True)
def post_purchase():
    return json_response(create_purchase(payload(), session["user_id"]), 201)


@api.post("/egresos")
@permission_required("egresos", write=True)
def post_expense():
    expense = create_expense(payload(), session["user_id"])
    return json_response({
        "id": expense.id,
        "date": expense.date.strftime("%Y-%m-%d"),
        "concept": expense.concept,
        "category": expense.category,
        "method": expense.method,
        "amount": expense.amount,
    }, 201)


@api.get("/egresos")
@permission_required("egresos")
def get_expenses_and_shrinkages():
    today = business_today()
    start_default = today.replace(day=1)
    start_raw = request.args.get("desde", start_default.isoformat())
    end_raw = request.args.get("hasta", today.isoformat())
    try:
        start_day = datetime.strptime(start_raw, "%Y-%m-%d").date()
        end_day = datetime.strptime(end_raw, "%Y-%m-%d").date()
    except ValueError:
        return jsonify(error="Las fechas deben tener formato AAAA-MM-DD."), 400
    if start_day > end_day:
        return jsonify(error="El rango de fechas no es válido."), 400
    start_at = business_midnight_utc(start_day)
    end_at = business_midnight_utc(end_day + timedelta(days=1))
    return json_response({
        "expenses": list_expenses(start_at, end_at),
        "shrinkages": list_shrinkages(start_at, end_at),
    })


@api.post("/tasa")
@login_required
def post_rate():
    user = current_user()
    if user.role != "root":
        abort(403)
    body = payload()
    today = business_today()
    if body.get("date") != today.isoformat():
        return jsonify(error="El ajuste manual solo puede registrarse para la fecha actual."), 400
    rate = set_manual_rate(today, body.get("rate"), session["user_id"])
    return json_response({"date": today.isoformat(), "rate": rate})


@api.post("/tasa/sincronizar")
@root_required
def post_rate_sync():
    result = sync_official_rate(session["user_id"], force=True)
    if result.rate is None:
        return jsonify(error=result.error or "No se pudo consultar la tasa BCV."), 502
    response = {
        "date": business_today().isoformat(),
        "rate": result.rate,
        "source": result.source,
        "source_date": result.source_date,
        "blocked": result.blocked,
    }
    if result.blocked or is_rate_blocked_today():
        response["error"] = (
            f"La tasa detectada es Bs. {result.rate} por USD ({result.source}, dato del "
            f"{result.source_date}). Es menor que el máximo previo: los cálculos automáticos "
            "siguen bloqueados hasta que root registre una tasa manual autorizada."
        )
        return json_response(response, 409)
    return json_response(response)


@api.get("/caja/resumen")
@permission_required("caja")
def get_cash_summary():
    data = cash_overview()
    return json_response({
        "period_start": data["period_start"],
        "opening_usd": data["opening_usd"],
        "opening_bs": data["opening_bs"],
        "expected": data["expected"],
        "currencies": data["currencies"],
        "draft_number": data["draft"].number if data["draft"] else None,
    })


@api.post("/caja/borrador")
@permission_required("caja", write=True)
def post_cash_draft():
    number = save_draft(payload(), session["user_id"])
    return json_response({"number": number}, 201)


@api.post("/caja/cierre")
@permission_required("caja", write=True)
def post_cash_close():
    closing = confirm_closing(payload(), session["user_id"])
    return json_response({"number": closing.number, "status": closing.status}, 201)
