from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, session, url_for
from sqlalchemy.exc import IntegrityError

from app.models import CashClosing, Company, Supplier, db
from app.services.accounting import build_report, dashboard_data
from app.services.administration import get_company, list_audit_events
from app.services.bcv_service import RateBlockedError, current_rate
from app.services.cash import cash_overview
from app.services.catalog import list_inventory_movements, list_products
from app.services.expenses import list_expenses, list_shrinkages
from app.services.purchases import list_purchases
from app.services.sales import get_invoice
from app.services.sales import list_payment_follow_up
from app.services.loans import (
    EQUIPMENT_LOCATIONS,
    EQUIPMENT_STATES,
    EQUIPMENT_TYPES,
    confirm_equipment_csv,
    get_loan,
    list_equipment_import_preview,
    list_equipment_movements,
    preview_equipment_csv,
)
from app.services.security import login_required, permission_required, root_required
from app.services.common import business_midnight_utc, business_today
from app.services.security import current_user
from app.services.imports import preview_excel, list_preview, confirm_excel

main = Blueprint("main", __name__)


@main.get("/dashboard")
@login_required
def dashboard():
    data = dashboard_data()
    return render_template(
        "dashboard.html",
        title="Panel principal",
        dashboard=data,
        products=data["inventory"]["products"],
        invoices=data["invoices"],
        metrics=data["metrics"],
        low_stock=data["low_stock"],
    )


@main.get("/productos")
@permission_required("productos")
def products():
    rows = list_products(include_archived=True, search=request.args.get("q", ""))
    return render_template(
        "products.html",
        title="Catálogo e inventario",
        products=rows,
        categories=sorted({row["category"] for row in rows}),
    )


@main.get("/kardex")
@permission_required("productos")
def kardex_view():
    rows = list_inventory_movements(
        kind=request.args.get("tipo") or None,
        product_code=request.args.get("producto") or None,
        search=request.args.get("q", ""),
    )
    return render_template(
        "kardex.html",
        title="Kardex de inventario",
        kardex=rows,
        products=list_products(include_archived=True),
        selected_kind=request.args.get("tipo", ""),
        selected_product=request.args.get("producto", ""),
    )


@main.get("/pos")
@permission_required("facturacion")
def pos():
    if current_user().role != "admin":
        abort(403)
    rate = current_rate()
    company = db.session.get(Company, 1)
    return render_template(
        "pos.html",
        title="Punto de venta",
        products=list_products(),
        payment_methods=["Pago Móvil", "Efectivo", "Transferencia", "Otro"],
        payment_destinations=(company.payment_destinations or {}) if company else {},
        rate=rate or 0,
    )


@main.get("/pagos/seguimiento")
@permission_required("facturacion")
def payment_follow_up():
    return render_template(
        "payment_follow_up.html",
        title="Pagos y seguimiento",
        follow_up=list_payment_follow_up(),
    )


@main.get("/prestamos")
@permission_required("prestamos")
def equipment_loans():
    return render_template(
        "loans.html",
        title="Préstamos de equipos",
        equipment_states=EQUIPMENT_STATES,
        equipment_availability=("DISPONIBLE", "PRESTADO"),
        equipment_locations=EQUIPMENT_LOCATIONS,
        equipment_types=EQUIPMENT_TYPES,
        selected_state=request.args.get("estado", ""),
        selected_availability=request.args.get("disponibilidad", ""),
        selected_location=request.args.get("lugar", ""),
        selected_search=request.args.get("q", ""),
        selected_date_from=request.args.get("desde", ""),
        selected_date_to=request.args.get("hasta", ""),
    )


@main.route("/prestamos/importar-csv", methods=["GET", "POST"])
@permission_required("prestamos", write=True)
def import_equipment_csv():
    if request.method == "POST":
        try:
            batch = preview_equipment_csv(request.files.get("file"), session["user_id"])
            preview = list_equipment_import_preview(batch.id)
            return render_template(
                "equipment_import.html",
                title="Importar equipos por CSV",
                batch_id=batch.id,
                filename=batch.filename,
                rows=preview["rows"],
                equipment_states=EQUIPMENT_STATES,
            )
        except (ValueError, LookupError) as error:
            flash(str(error), "error")
    return render_template(
        "equipment_import.html",
        title="Importar equipos por CSV",
        batch_id=None,
        filename=None,
        rows=[],
        equipment_states=EQUIPMENT_STATES,
    )


@main.post("/prestamos/importar-csv/<int:batch_id>/confirmar")
@permission_required("prestamos", write=True)
def confirm_import_equipment_csv(batch_id):
    corrections = {
        str(row_number).strip(): value
        for row_number, value in request.form.items()
        if row_number.startswith("state_")
        for value in [value]
    }
    corrections = {key.replace("state_", "", 1): value for key, value in corrections.items()}
    try:
        confirm_equipment_csv(batch_id, corrections, session["user_id"])
        flash("Lote de equipos aplicado correctamente.", "success")
    except (ValueError, LookupError, IntegrityError) as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(url_for("main.import_equipment_csv"))
    return redirect(url_for("main.equipment_loans"))


@main.get("/prestamos/<int:loan_id>/constancia")
@permission_required("prestamos")
def loan_certificate(loan_id):
    loan = get_loan(loan_id)
    if loan is None:
        abort(404)
    return render_template(
        "loan_certificate.html",
        title="Constancia de entrega",
        loan=loan,
        company=get_company(),
    )


@main.get("/compras")
@permission_required("compras")
def purchases():
    today = business_today()
    start = today.replace(day=1)
    rows = list_purchases(business_midnight_utc(start), business_midnight_utc(today + timedelta(days=1)))
    return render_template(
        "purchases.html",
        title="Compras y entradas",
        purchases=rows,
        products=list_products(),
        suppliers=db.session.scalars(db.select(Supplier).where(Supplier.is_active.is_(True)).order_by(Supplier.name)).all(),
        metrics={
            "count": len(rows),
            "total": sum((row["total"] for row in rows), start=0),
            "item_count": sum((row["count"] for row in rows), start=0),
        },
    )


@main.get("/gastos")
@permission_required("egresos")
def expenses():
    today = business_today()
    start = today.replace(day=1)
    end = today + timedelta(days=1)
    products = list_products()
    start_at = business_midnight_utc(start)
    end_at = business_midnight_utc(end)
    return render_template(
        "expenses.html",
        title="Gastos y mermas",
        expenses=list_expenses(business_midnight_utc(start), business_midnight_utc(end)),
        shrinkages=list_shrinkages(start_at, end_at),
        products=products,
        period_start=start.isoformat(),
        period_end=end.isoformat(),
        payment_methods=["Efectivo USD", "Efectivo Bs", "Pago Móvil", "Transferencia", "Punto de Venta"],
    )


@main.get("/caja")
@permission_required("caja")
def cash():
    data = cash_overview()
    history = [{
        "date": row.period_end.strftime("%Y-%m-%d %H:%M") if row.period_end else "",
        "operator": row.confirmer.full_name if row.confirmer else "—",
        "expected": sum((item.expected for item in row.counts if item.currency == "USD"), start=0),
        "counted": sum((item.counted for item in row.counts if item.currency == "USD"), start=0),
        "difference": sum((item.difference for item in row.counts if item.currency == "USD"), start=0),
        "status": row.status,
        "number": row.number,
    } for row in data["history"]]
    data["history"] = history
    return render_template("cash.html", title="Corte de caja", cash=data)


@main.get("/caja/<number>/acta/<file_format>")
@permission_required("caja")
def cash_act(number, file_format):
    if file_format not in {"pdf", "xlsx"}:
        abort(404)
    closing = db.session.scalar(
        db.select(CashClosing).where(CashClosing.number == number)
    )
    if closing is None:
        abort(404)
    if closing.status != "CONFIRMADO":
        abort(409, description="El acta solo está disponible para cierres confirmados.")
    from app.services.exports import build_cash_pdf, build_cash_xlsx
    content = build_cash_pdf(closing, get_company()) if file_format == "pdf" else build_cash_xlsx(closing, get_company())
    mime = "application/pdf" if file_format == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return send_file(
        BytesIO(content),
        mimetype=mime,
        as_attachment=True,
        download_name=f"acta-cierre-{closing.number}.{file_format}",
    )


@main.get("/auditoria")
@root_required
def audit():
    return render_template("audit.html", title="Bitácora de auditoría", audit_logs=list_audit_events(
        module=request.args.get("modulo") or None,
        search=request.args.get("q") or None,
    ))


@main.get("/usuarios")
@root_required
def users():
    from app.services.administration import list_users
    from app.models import PERMISSION_KEYS
    labels = {
        "facturacion": "Comprobantes de pago",
        "productos": "Productos",
        "prestamos": "Préstamos de equipos",
        "compras": "Compras",
        "egresos": "Egresos",
        "caja": "Caja",
        "reportes": "Reportes",
    }
    return render_template(
        "users.html",
        title="Usuarios y permisos",
        users=list_users(),
        admin_permissions=[{"key": key, "label": labels[key]} for key in PERMISSION_KEYS],
    )


@main.get("/empresa")
@root_required
def company():
    return render_template(
        "company.html",
        title="Datos de la empresa",
        company=get_company(),
        rate=current_rate(),
    )


@main.get("/ticket/<invoice_number>")
@permission_required("facturacion")
def ticket_by_number(invoice_number):
    invoice = get_invoice(invoice_number)
    if invoice is None:
        abort(404)
    company_data = get_company()
    return render_template("ticket.html", invoice=invoice, company=company_data)


@main.get("/reporte")
@permission_required("reportes")
def report():
    today = business_today()
    start_default = today.replace(day=1).isoformat()
    start = request.args.get("desde", start_default)
    end = request.args.get("hasta", today.isoformat())
    report_type = request.args.get("tipo", "operaciones")
    if report_type not in {"operaciones", "inventario", "equipos"}:
        abort(400, description="Selecciona un tipo de reporte válido.")
    report_builder = list_equipment_movements if report_type == "equipos" else build_report
    try:
        data = report_builder(start, end)
    except RateBlockedError as error:
        abort(409, description=str(error))
    except ValueError as error:
        data = report_builder(start_default, today.isoformat())
        report_error = str(error)
        start, end = start_default, today.isoformat()
    else:
        report_error = None
    return render_template(
        "report.html",
        title="Reportes",
        report=data,
        start_date=start,
        end_date=end,
        report_type=report_type,
        report_error=report_error,
        today=today.isoformat(),
    )


@main.get("/reporte/impresion")
@permission_required("reportes")
def print_report():
    report_type = request.args.get("tipo", "operaciones")
    if report_type not in {"operaciones", "inventario", "equipos"}:
        abort(400, description="Selecciona un tipo de reporte válido.")
    report_builder = list_equipment_movements if report_type == "equipos" else build_report
    try:
        data = report_builder(request.args.get("desde"), request.args.get("hasta"))
    except RateBlockedError as error:
        abort(409, description=str(error))
    except ValueError as error:
        abort(400, description=str(error))
    if report_type == "equipos":
        return render_template(
            "equipment_movements_print.html",
            report=data,
            start_date=data["start_date"],
            end_date=data["end_date"],
            report_type=report_type,
            company=get_company(),
        )
    return render_template(
        "report_print.html",
        report=data,
        start_date=data["start_date"],
        end_date=data["end_date"],
        report_type=report_type,
        company=get_company(),
    )


@main.get("/reporte/descargar/<file_format>")
@permission_required("reportes")
def download_report(file_format):
    if file_format not in {"pdf", "xlsx"}:
        abort(404)
    report_type = request.args.get("tipo", "operaciones")
    if report_type not in {"operaciones", "inventario", "equipos"}:
        abort(400, description="Selecciona un tipo de reporte válido.")
    report_builder = list_equipment_movements if report_type == "equipos" else build_report
    try:
        data = report_builder(request.args.get("desde"), request.args.get("hasta"))
    except RateBlockedError as error:
        abort(409, description=str(error))
    except ValueError as error:
        abort(400, description=str(error))
    from app.services.exports import (
        build_equipment_movements_pdf,
        build_equipment_movements_xlsx,
        build_pdf,
        build_xlsx,
    )
    company = get_company()
    if report_type == "equipos":
        output = (
            build_equipment_movements_pdf(data, company)
            if file_format == "pdf"
            else build_equipment_movements_xlsx(data, company)
        )
    else:
        output = build_pdf(data, report_type, company) if file_format == "pdf" else build_xlsx(data, report_type, company)
    mime = "application/pdf" if file_format == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return send_file(
        BytesIO(output),
        mimetype=mime,
        as_attachment=True,
        download_name=f"fundaprofaces-{report_type}-{data['start_date']}-a-{data['end_date']}.{file_format}",
    )


@main.get("/importaciones")
@permission_required("productos")
def imports():
    return render_template("imports.html", title="Importación de productos")


@main.post("/importaciones/preview")
@permission_required("productos", write=True)
def imports_preview():
    file = request.files.get("file")
    if file is None:
        flash("Selecciona un archivo .xlsx.", "error")
        return redirect(url_for("main.imports"))
    try:
        batch = preview_excel(file, session["user_id"])
        db.session.commit()
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("main.imports"))
    return redirect(url_for("main.imports_preview_view", batch_id=batch.id))


@main.get("/importaciones/<int:batch_id>")
@permission_required("productos")
def imports_preview_view(batch_id):
    try:
        preview = list_preview(batch_id)
    except LookupError:
        abort(404)
    all_valid = all(row["is_valid"] for row in preview["rows"]) and bool(preview["rows"])
    status_message = "Todas las filas son válidas." if all_valid else "Hay filas con errores. Corrige antes de confirmar."
    return render_template(
        "imports.html",
        title="Importación de productos",
        batch_id=preview["id"],
        filename=preview["filename"],
        rows=preview["rows"],
        all_valid=all_valid,
        status_message=status_message,
    )


@main.post("/importaciones/<int:batch_id>/confirmar")
@permission_required("productos", write=True)
def import_confirm(batch_id):
    try:
        batch = confirm_excel(batch_id, session["user_id"])
        db.session.commit()
        flash(f"Importación aplicada: {batch.status}.", "success")
    except (ValueError, LookupError) as error:
        flash(str(error), "error")
        return redirect(url_for("main.imports_preview_view", batch_id=batch_id))
    return redirect(url_for("main.products"))
