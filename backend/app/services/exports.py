from io import BytesIO
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.drawing.image import Image as SpreadsheetImage
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.worksheet.page import PageMargins
from PIL import Image as PILImage, ImageChops
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image as PDFImage,
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table as PDFTable,
    TableStyle,
)
from app.services.common import business_now


MONEY_FORMAT = '$ #,##0.00;[Red]-$ #,##0.00'
VES_FORMAT = '"Bs. " #,##0.00;[Red]"Bs. " -#,##0.00'
THIN_GRAY = Side(style="thin", color="808080")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
LOGO_PATH = next(
    (
        candidate
        for candidate in (
            Path(__file__).resolve().parents[3] / "frontend" / "static" / "images" / "logo-fundaprofaces.png",
            Path("/frontend/static/images/logo-fundaprofaces.png"),
        )
        if candidate.is_file()
    ),
    Path("/frontend/static/images/logo-fundaprofaces.png"),
)


def _logo_png():
    with PILImage.open(LOGO_PATH) as source:
        image = source.convert("RGB")
    difference = ImageChops.difference(image, PILImage.new("RGB", image.size, "white")).convert("L")
    bounds = difference.point(lambda value: 255 if value > 24 else 0).getbbox()
    if bounds is None:
        raise RuntimeError(f"No se encontró contenido visible en el logo: {LOGO_PATH}")
    left, top, right, bottom = bounds
    padding = 6
    cropped = image.crop((
        max(0, left - padding),
        max(0, top - padding),
        min(image.width, right + padding),
        min(image.height, bottom + padding),
    ))
    output = BytesIO()
    cropped.save(output, format="PNG")
    return output.getvalue()


def _add_spreadsheet_logo(sheet, anchor):
    image = SpreadsheetImage(BytesIO(_logo_png()))
    aspect_ratio = image.width / image.height
    image.width = 96
    image.height = 96 / aspect_ratio
    sheet.add_image(image, anchor)


def _pdf_institution_header(company, subtitle, width, styles):
    logo_data = _logo_png()
    with PILImage.open(BytesIO(logo_data)) as logo:
        logo_height = 36 * mm * logo.height / logo.width
    image = PDFImage(BytesIO(logo_data), width=36 * mm, height=logo_height)
    institution_style = ParagraphStyle(
        "InstitutionName",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
    )
    subtitle_style = ParagraphStyle(
        "InstitutionSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=11,
    )
    address = " · ".join(
        escape(str(value)) for value in (company["address"], company["phone"]) if value
    )
    details = [
        Paragraph(escape(str(company["name"])), institution_style),
    ]
    if address:
        details.append(Paragraph(address, styles["Normal"]))
    details.append(Paragraph(escape(subtitle), subtitle_style))
    header = PDFTable([[image, details]], colWidths=[42 * mm, width - 42 * mm])
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LINEBELOW", (0, 0), (-1, -1), 0.6, colors.black),
    ]))
    return header


def _style_sheet(sheet):
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False
    for cell in sheet[1]:
        cell.font = Font(name="Arial", bold=True, color="000000")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=THIN_GRAY)
    sheet.row_dimensions[1].height = 30
    for column in sheet.columns:
        width = min(max(max(len(str(cell.value or "")) for cell in column) + 2, 12), 42)
        sheet.column_dimensions[column[0].column_letter].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, (int, float, Decimal)):
                cell.number_format = MONEY_FORMAT
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_margins = PageMargins(left=0.25, right=0.25, top=0.5, bottom=0.5, header=0.2, footer=0.2)
    sheet.print_title_rows = "1:1"


def _neutralize_spreadsheet_formulas(workbook):
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                    candidate = cell.value.lstrip(" \t\r\n")
                    if candidate.startswith(FORMULA_PREFIXES):
                        cell.quotePrefix = True
                        if cell.value.startswith("\r"):
                            cell.value = "\n" + cell.value[1:]


def build_xlsx(report, report_type, company):
    workbook = Workbook()
    overview = workbook.active
    overview.title = "Resumen"
    overview.append(["FUNDAPROFACES", company["name"]])
    _add_spreadsheet_logo(overview, "C1")
    overview.append(["Período", f"{report['start_date']} a {report['end_date']}"])
    overview.append(["Tipo de reporte", report_type])
    metrics = report["metrics"]
    overview.append(["Ventas registradas (USD)", metrics["sales"]])
    overview.append(["Costo de ventas (USD)", metrics["cogs"]])
    overview.append(["Utilidad bruta (USD)", metrics["gross_profit"]])
    overview.append(["Compras (USD)", metrics["purchases"]])
    overview.append(["Gastos operativos (USD)", metrics["expenses"]])
    overview.append(["Mermas valorizadas (USD)", metrics["shrinkages"]])
    overview.append(["Utilidad operativa (USD)", metrics["operating_profit"]])
    overview.append(["Flujo neto de caja (USD)", metrics["cash_flow"]])
    for row in overview.iter_rows(min_row=5, min_col=2):
        row[0].number_format = MONEY_FORMAT
    overview.column_dimensions["A"].width = 28
    overview.column_dimensions["B"].width = 42
    overview.sheet_view.showGridLines = False
    overview.page_setup.orientation = "portrait"
    overview.page_setup.fitToWidth = 1

    inventory = workbook.create_sheet("Inventario al corte")
    inventory.append([
        "Código", "Producto", "Categoría", "Existencia", "Unidad",
        "Costo unitario USD", "Valor costo USD", "Valor costo Bs.", "Precio USD",
    ])
    for item in report["inventory"]["products"]:
        inventory.append([
            item["code"], item["name"], item["category"], item["stock"], item["unit"],
            item["cost"], item["cost_total"], item["cost_total_bs"], item["price"],
        ])
    _style_sheet(inventory)
    for row in inventory.iter_rows(min_row=2):
        for index in (5, 6, 8):
            row[index].number_format = MONEY_FORMAT
        row[7].number_format = VES_FORMAT

    invoices = workbook.create_sheet("Comprobantes")
    invoices.append(["Factura", "Fecha", "Cliente", "Métodos de pago", "Total USD", "Total Bs.", "Tasa BCV", "Estado"])
    for item in report["sales"]:
        invoices.append([
            item["number"], item["issue_date"], item["customer"], item["method"],
            item["total"], item["total_bs"], item["rate"], item["status"],
        ])
    _style_sheet(invoices)
    for row in invoices.iter_rows(min_row=2):
        row[4].number_format = MONEY_FORMAT
        row[5].number_format = VES_FORMAT
        row[6].number_format = "0.0000"

    payments = workbook.create_sheet("Abonos")
    payments.append([
        "Fecha", "Factura", "ID pago", "Cliente", "Método", "Monto recibido",
        "Moneda", "Equivalente USD", "Referencia", "Estado",
    ])
    for item in report["payments"]:
        payments.append([
            item["date"], item["invoice_number"], item["id"], item["customer"],
            item["method"], item["amount"], item["currency"],
            item["equivalent_usd"], item["reference"], item["status"],
        ])
    _style_sheet(payments)
    for row in payments.iter_rows(min_row=2):
        row[2].number_format = "0"
        row[5].number_format = MONEY_FORMAT if row[6].value == "USD" else VES_FORMAT
        row[7].number_format = MONEY_FORMAT

    reversals = workbook.create_sheet("Reversos")
    reversals.append([
        "Fecha", "Factura", "ID pago", "Método", "Monto", "Moneda",
        "Equivalente USD", "Referencia", "Motivo", "Registrado por",
        "Estado reembolso", "Fecha reembolso", "Referencia reembolso", "Reembolso registrado por",
    ])
    for item in report["payment_reversals"]:
        reversals.append([
            item["date"].strftime("%Y-%m-%d %H:%M:%S"),
            item["invoice_number"],
            item["payment_id"],
            item["method"],
            item["amount"],
            item["currency"],
            item["equivalent_usd"],
            item["reference"],
            item["reason"],
            item["created_by"],
            item["status"],
            item["refund_date"].strftime("%Y-%m-%d %H:%M:%S") if item["refund_date"] else "",
            item["refund_reference"],
            item["refunded_by"],
        ])
    _style_sheet(reversals)
    for row in reversals.iter_rows(min_row=2):
        row[4].number_format = MONEY_FORMAT if row[5].value == "USD" else VES_FORMAT
        row[6].number_format = MONEY_FORMAT

    purchases = workbook.create_sheet("Compras")
    purchases.append(["Compra", "Fecha", "Proveedor", "Artículos", "Total USD", "Total Bs.", "Tasa"])
    for item in report["purchases"]:
        purchases.append([
            item["number"], item["date"], item["supplier"], item["count"],
            item["total"], item["total_bs"], item["rate"],
        ])
    _style_sheet(purchases)
    for row in purchases.iter_rows(min_row=2):
        row[4].number_format = MONEY_FORMAT
        row[5].number_format = VES_FORMAT
        row[6].number_format = "0.0000"

    expenses = workbook.create_sheet("Gastos operativos")
    expenses.append(["Fecha", "Concepto", "Categoría", "Método de pago", "Monto USD"])
    for item in report["expenses"]:
        expenses.append([
            item["date"], item["concept"], item["category"], item["method"], item["amount"],
        ])
    _style_sheet(expenses)
    for row in expenses.iter_rows(min_row=2):
        row[4].number_format = MONEY_FORMAT

    movement_sheet = workbook.create_sheet("Kardex")
    movement_sheet.append(["Fecha", "Tipo", "Código", "Producto", "Cantidad", "Saldo", "Referencia", "Detalle"])
    for item in report["inventory_events"]:
        movement_sheet.append([
            item["date"].strftime("%Y-%m-%d %H:%M:%S"),
            item["type"], item["product_code"], item["product"],
            item["quantity"], item["balance"], item["reference"], item["note"],
        ])
    _style_sheet(movement_sheet)
    movement_sheet.column_dimensions["E"].number_format = "0.0000"
    movement_sheet.column_dimensions["F"].number_format = "0.0000"

    rates = workbook.create_sheet("Tasas BCV")
    rates.append(["Fecha", "Tasa Bs. por USD", "Fuente"])
    for item in report["rates"]:
        rates.append([item["rate_date"], item["rate"], item["source"]])
    _style_sheet(rates)
    for row in rates.iter_rows(min_row=2):
        row[1].number_format = "0.0000"

    output = BytesIO()
    _neutralize_spreadsheet_formulas(workbook)
    workbook.save(output)
    return output.getvalue()


def _report_footer(canvas, document, company):
    canvas.saveState()
    canvas.setStrokeColor(colors.black)
    canvas.setLineWidth(0.35)
    canvas.line(15 * mm, 12 * mm, 195 * mm, 12 * mm)
    canvas.setFont("Helvetica", 7)
    canvas.drawString(15 * mm, 8 * mm, company["name"])
    canvas.drawRightString(195 * mm, 8 * mm, f"Página {document.page}")
    canvas.restoreState()


def build_pdf(report, report_type, company):
    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=18 * mm,
        title=f"Fundaprofaces · {report_type}",
        author=company["name"],
    )
    styles = getSampleStyleSheet()
    story = [
        _pdf_institution_header(
            company,
            "FUNDAPROFACES · FACES-UC",
            document.width,
            styles,
        ),
        Spacer(1, 8),
        Paragraph("REPORTE OFICIAL · INVENTARIO" if report_type == "inventario" else "REPORTE OFICIAL · OPERACIONES", styles["Heading2"]),
        Paragraph(f"Período: {report['start_date']} al {report['end_date']} · Generado: {datetime_now()}", styles["Normal"]),
        Spacer(1, 8),
    ]
    metrics = report["metrics"]
    summary = [
        ["Ventas registradas", f"$ {metrics['sales']:,.2f}", "Costo de ventas", f"$ {metrics['cogs']:,.2f}"],
        ["Utilidad bruta", f"$ {metrics['gross_profit']:,.2f}", "Compras", f"$ {metrics['purchases']:,.2f}"],
        ["Gastos operativos", f"$ {metrics['expenses']:,.2f}", "Utilidad operativa", f"$ {metrics['operating_profit']:,.2f}"],
        ["Mermas valorizadas", f"$ {metrics['shrinkages']:,.2f}", "Flujo neto de caja", f"$ {metrics['cash_flow']:,.2f}"],
        ["Cobros", f"$ {metrics['collected']:,.2f}", "—", "—"],
    ]
    story.append(_table(summary, [50 * mm, 35 * mm, 50 * mm, 35 * mm], header=False))
    story.append(Spacer(1, 10))

    if report_type == "inventario":
        story.append(Paragraph(f"Existencias valoradas al {report['end_date']}", styles["Heading2"]))
        if report["inventory"]["rate"] is None:
            story.append(Paragraph("No existe tasa registrada para el día de corte; no se convierte el inventario a bolívares.", styles["Normal"]))
        inventory_rows = [["Código", "Producto", "Categoría", "Existencia", "Costo unitario", "Costo total USD", "Costo total Bs."]]
        inventory_rows.extend([
            [
                item["code"], item["name"], item["category"],
                f"{item['stock']} {item['unit']}", f"$ {item['cost']:,.4f}",
                f"$ {item['cost_total']:,.2f}",
                f"Bs. {item['cost_total_bs']:,.2f}" if item["cost_total_bs"] is not None else "—",
            ] for item in report["inventory"]["products"]
        ])
        story.append(_table(inventory_rows, [24 * mm, 54 * mm, 32 * mm, 25 * mm, 27 * mm, 27 * mm, 27 * mm]))
    else:
        story.append(Paragraph("Comprobantes del período", styles["Heading2"]))
        invoice_rows = [["Factura", "Fecha", "Cliente", "Métodos", "USD", "Bs.", "Estado"]]
        invoice_rows.extend([
            [
                item["number"], item["issue_date"], item["customer"], item["method"],
                f"$ {item['total']:,.2f}", f"Bs. {item['total_bs']:,.2f}", item["status"],
            ] for item in report["sales"]
        ])
        story.append(_table(invoice_rows, [25 * mm, 30 * mm, 45 * mm, 50 * mm, 24 * mm, 26 * mm, 20 * mm]))
        story.append(Spacer(1, 8))
        story.append(Paragraph("Abonos y pagos recibidos", styles["Heading2"]))
        payment_rows = [[
            "Fecha", "Factura", "Pago", "Cliente", "Método",
            "Monto recibido", "Equiv. USD", "Referencia", "Estado",
        ]]
        payment_rows.extend([
            [
                item["date"], item["invoice_number"], str(item["id"]), item["customer"],
                item["method"], f"{item['amount']:,.2f} {item['currency']}",
                f"$ {item['equivalent_usd']:,.2f}", item["reference"] or "—", item["status"],
            ]
            for item in report["payments"]
        ])
        if not report["payments"]:
            payment_rows.append([
                "—", "—", "—", "—", "—", "—", "—", "—", "Sin pagos en el período",
            ])
        story.append(_table(
            payment_rows,
            [24 * mm, 23 * mm, 12 * mm, 35 * mm, 30 * mm, 30 * mm, 22 * mm, 35 * mm, 20 * mm],
        ))
        if report["payment_reversals"]:
            story.append(Spacer(1, 8))
            story.append(Paragraph("Reversos / reembolsos de pagos", styles["Heading2"]))
            reversal_rows = [[
                "Fecha reverso", "Factura", "Pago", "Método", "Monto",
                "USD", "Estado", "Fecha reembolso", "Ref. reembolso", "Motivo",
            ]]
            reversal_rows.extend([
                [
                    item["date"].strftime("%Y-%m-%d %H:%M"),
                    item["invoice_number"],
                    str(item["payment_id"]),
                    item["method"],
                    f"{item['amount']:,.2f} {item['currency']}",
                    f"$ {item['equivalent_usd']:,.2f}",
                    item["status"],
                    item["refund_date"].strftime("%Y-%m-%d %H:%M") if item["refund_date"] else "Pendiente",
                    item["refund_reference"] or "—",
                    item["reason"],
                ]
                for item in report["payment_reversals"]
            ])
            story.append(_table(
                reversal_rows,
                [21 * mm, 22 * mm, 10 * mm, 24 * mm, 18 * mm, 17 * mm, 19 * mm, 23 * mm, 28 * mm, 67 * mm],
            ))
        story.append(Spacer(1, 8))
        story.append(Paragraph("Compras y gastos operativos", styles["Heading2"]))
        expenses_rows = [["Fecha", "Tipo", "Concepto / proveedor", "Categoría / método", "Monto USD"]]
        expenses_rows.extend([
            [item["date"], "Gasto", item["concept"], f"{item['category']} · {item['method']}", f"$ {item['amount']:,.2f}"]
            for item in report["expenses"]
        ])
        expenses_rows.extend([
            [item["date"], "Compra", item["supplier"], item["number"], f"$ {item['total']:,.2f}"]
            for item in report["purchases"]
        ])
        story.append(_table(expenses_rows, [28 * mm, 20 * mm, 65 * mm, 55 * mm, 28 * mm]))

    if report["inventory_events"]:
        story.append(PageBreak())
        story.append(Paragraph("Movimientos de inventario", styles["Heading2"]))
        movements = [["Fecha", "Tipo", "Producto", "Cantidad", "Saldo", "Referencia", "Detalle"]]
        movements.extend([
            [
                item["date"].strftime("%Y-%m-%d %H:%M"), item["type"],
                item["product"], str(item["quantity"]), str(item["balance"]),
                item["reference"], item["note"],
            ] for item in report["inventory_events"]
        ])
        story.append(_table(movements, [28 * mm, 24 * mm, 38 * mm, 20 * mm, 20 * mm, 30 * mm, 62 * mm]))
    document.build(
        story,
        onFirstPage=lambda canvas, doc: _report_footer(canvas, doc, company),
        onLaterPages=lambda canvas, doc: _report_footer(canvas, doc, company),
    )
    return output.getvalue()


def _table(rows, widths, header=True):
    table = LongTable(rows, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    commands = [
        ("GRID", (0, 0), (-1, -1), 0.35, colors.black),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.black),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    if header:
        commands.extend([
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black),
        ])
    else:
        commands.append(("FONTNAME", (0, 0), (-1, -1), "Helvetica"))
    table.setStyle(TableStyle(commands))
    return table


def build_cash_pdf(closing, company):
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm)
    styles = getSampleStyleSheet()
    story = [
        _pdf_institution_header(
            company,
            "ACTA DE CIERRE DE CAJA",
            doc.width,
            styles,
        ),
        Spacer(1, 8),
        Paragraph(f"ACTA DE CIERRE DE CAJA · {closing.number}", styles["Heading2"]),
        Paragraph(f"Período: {closing.period_start:%Y-%m-%d %H:%M} a {closing.period_end:%Y-%m-%d %H:%M}", styles["Normal"]),
        Spacer(1, 10),
    ]
    rows = [["Método", "Moneda", "Esperado", "Contado", "Diferencia"]]
    rows.extend([
        [item.method, item.currency, f"{item.expected:,.2f}", f"{item.counted:,.2f}", f"{item.difference:,.2f}"]
        for item in closing.counts
    ])
    story.append(_table(rows, [45 * mm, 25 * mm, 32 * mm, 32 * mm, 32 * mm]))
    story.extend([
        Spacer(1, 12),
        Paragraph(f"Observaciones: {escape(str(closing.observations or '—'))}", styles["Normal"]),
        Spacer(1, 45),
        _table([["____________________________", "____________________________"], ["Responsable del cierre", "Supervisor / Auditor"]], [75 * mm, 75 * mm], header=False),
    ])
    doc.build(story)
    return output.getvalue()


def build_cash_xlsx(closing, company):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Acta de cierre"
    sheet.append([company["name"]])
    _add_spreadsheet_logo(sheet, "C1")
    sheet.append([f"ACTA DE CIERRE · {closing.number}"])
    sheet.append(["Desde", closing.period_start.strftime("%Y-%m-%d %H:%M")])
    sheet.append(["Hasta", closing.period_end.strftime("%Y-%m-%d %H:%M")])
    sheet.append(["Método", "Moneda", "Esperado", "Contado", "Diferencia"])
    for item in closing.counts:
        sheet.append([item.method, item.currency, item.expected, item.counted, item.difference])
    sheet.append(["Observaciones", closing.observations])
    _style_sheet(sheet)
    for row in sheet.iter_rows(min_row=7):
        for cell in row[2:5]:
            cell.number_format = MONEY_FORMAT if row[1].value == "USD" else VES_FORMAT
    output = BytesIO()
    _neutralize_spreadsheet_formulas(workbook)
    workbook.save(output)
    return output.getvalue()


def build_equipment_movements_xlsx(report, company):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Movimientos equipos"
    sheet.append([
        "Fecha y hora", "Movimiento", "N.º préstamo", "Código del equipo",
        "Equipo", "Persona receptora", "Identificación", "Contacto",
        "Responsable de entrega", "Estado del préstamo", "Condición",
    ])
    for item in report["movements"]:
        sheet.append([
            item["date"],
            item["type"],
            item["loan_number"],
            item["equipment_code"],
            item["equipment_name"],
            item["recipient_name"],
            item["recipient_identity"],
            item["recipient_contact"],
            item["delivered_by"],
            item["status"],
            item["condition"],
        ])
    _style_sheet(sheet)
    sheet.freeze_panes = "A2"

    summary = workbook.create_sheet("Resumen")
    summary.append(["FUNDAPROFACES", company["name"]])
    _add_spreadsheet_logo(summary, "C1")
    summary.append(["Período", f"{report['start_date']} a {report['end_date']}"])
    summary.append(["Salidas por préstamo", report["summary"]["exits"]])
    summary.append(["Entradas por devolución", report["summary"]["entries"]])
    summary.append(["Total de movimientos", report["summary"]["total"]])
    summary.column_dimensions["A"].width = 32
    summary.column_dimensions["B"].width = 42
    summary.sheet_view.showGridLines = False

    status = workbook.create_sheet("Estado y desincorporación")
    status.append(["Estado", "Código", "Inventario", "Equipo", "Fabricante", "Modelo", "Serial UC", "Número de serie", "Ubicación", "Situación"])
    for item in report.get("equipment_status", []):
        status.append([
            item["state"], item["code"], item["inventory_number"],
            item["name"], item["manufacturer"], item["model"],
            item["serial_uc"], item["serial_number"], item["location"],
            "Activo en oficina" if item["active_office"] else "Desincorporar definitivamente",
        ])
    _style_sheet(status)
    status.freeze_panes = "A2"

    output = BytesIO()
    _neutralize_spreadsheet_formulas(workbook)
    workbook.save(output)
    return output.getvalue()


def build_equipment_movements_pdf(report, company):
    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=18 * mm,
        title="Fundaprofaces · Movimientos de equipos prestables",
        author=company["name"],
    )
    styles = getSampleStyleSheet()
    story = [
        _pdf_institution_header(
            company,
            "REPORTE DE MOVIMIENTOS DE EQUIPOS PRESTABLES",
            document.width,
            styles,
        ),
        Spacer(1, 8),
        Paragraph(
            f"Período: {escape(report['start_date'])} al {escape(report['end_date'])}"
            f" · Generado: {datetime_now()}",
            styles["Normal"],
        ),
        Spacer(1, 8),
    ]
    summary = [
        ["Salidas por préstamo", str(report["summary"]["exits"]),
         "Entradas por devolución", str(report["summary"]["entries"]),
         "Total", str(report["summary"]["total"])]
    ]
    story.append(_table(summary, [40 * mm, 18 * mm, 48 * mm, 18 * mm, 18 * mm, 18 * mm], header=False))
    story.append(Spacer(1, 10))
    story.append(Paragraph("Estado físico y desincorporación", styles["Heading2"]))
    status_rows = [["Estado", "Código / inventario", "Equipo", "Ubicación", "Situación"]]
    status_rows.extend([
        [
            item["state"],
            f"{item['code']} · {item['inventory_number'] or '—'}",
            f"{item['name']} · {item['manufacturer'] or '—'} · {item['model'] or '—'}",
            item["location"] or "—",
            "Activo en oficina" if item["active_office"] else "Desincorporar definitivamente",
        ]
        for item in report.get("equipment_status", [])
    ] or [["—", "Sin equipos", "—", "—", "—"]])
    story.append(_table(status_rows, [35 * mm, 45 * mm, 72 * mm, 45 * mm, 55 * mm]))
    story.append(Spacer(1, 10))
    rows = [[
        "Fecha y hora", "Movimiento", "Préstamo", "Código", "Equipo",
        "Receptor / identificación", "Contacto", "Entregó", "Condición",
    ]]
    rows.extend([
        [
            item["date"],
            item["type"],
            item["loan_number"],
            item["equipment_code"],
            item["equipment_name"],
            f"{item['recipient_name']} · {item['recipient_identity']}",
            item["recipient_contact"],
            item["delivered_by"],
            item["condition"] or "—",
        ]
        for item in report["movements"]
    ] or [["—", "Sin movimientos", "—", "—", "—", "—", "—", "—", "—"]])
    story.append(_table(
        rows,
        [25 * mm, 30 * mm, 22 * mm, 22 * mm, 36 * mm, 42 * mm, 28 * mm, 30 * mm, 35 * mm],
    ))
    document.build(
        story,
        onFirstPage=lambda canvas, doc: _report_footer(canvas, doc, company),
        onLaterPages=lambda canvas, doc: _report_footer(canvas, doc, company),
    )
    return output.getvalue()


def datetime_now():
    return business_now().strftime("%Y-%m-%d %H:%M")
