"""
Invoice generation — produces a PDF invoice for a confirmed order, meant to
be downloaded and shipped alongside the physical goods (or attached to the
shipment-ready email).

Kept as a pure function that returns bytes, so it can be used both by the
download endpoint and, later, as an email attachment — no disk writes
required unless the caller wants one.
"""
import io
from datetime import datetime
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_RIGHT

from .models import Order

BUSINESS_NAME = "Order Desk Textiles"
BUSINESS_TAGLINE = "Wholesale garment & textile supply"
BUSINESS_ADDRESS = "Rourkela, Odisha, India"

INDIGO = colors.HexColor("#233A5E")
TURMERIC = colors.HexColor("#C68A1E")
MUTED = colors.HexColor("#8A8072")
LIGHT = colors.HexColor("#EBEFF6")


def _money(v) -> str:
    return f"Rs. {v:,.2f}"


def generate_invoice_pdf(order: Order) -> bytes:
    """Builds an invoice PDF for the given order and returns it as bytes."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        topMargin=0.6 * inch, bottomMargin=0.6 * inch,
        leftMargin=0.7 * inch, rightMargin=0.7 * inch,
    )
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle("InvoiceTitle", parent=styles["Title"], textColor=INDIGO, fontSize=22, spaceAfter=2)
    label_style = ParagraphStyle("Label", parent=styles["Normal"], textColor=MUTED, fontSize=8, spaceAfter=1)
    value_style = ParagraphStyle("Value", parent=styles["Normal"], fontSize=10.5, spaceAfter=6)
    business_style = ParagraphStyle("Business", parent=styles["Normal"], textColor=MUTED, fontSize=9, leading=13)
    right_label = ParagraphStyle("RightLabel", parent=label_style, alignment=TA_RIGHT)
    right_value = ParagraphStyle("RightValue", parent=value_style, alignment=TA_RIGHT)

    story = []

    # --- Header: business identity + invoice meta ---
    header_data = [
        [
            Paragraph(BUSINESS_NAME, title_style),
            Paragraph(f"INVOICE", ParagraphStyle("InvNo", parent=title_style, alignment=TA_RIGHT, fontSize=18)),
        ],
        [
            Paragraph(f"{BUSINESS_TAGLINE}<br/>{BUSINESS_ADDRESS}", business_style),
            Paragraph(
                f"Invoice #: INV-{order.id:05d}<br/>"
                f"Order #: {order.id}<br/>"
                f"Date: {datetime.utcnow().strftime('%d %b %Y')}",
                ParagraphStyle("InvMeta", parent=business_style, alignment=TA_RIGHT),
            ),
        ],
    ]
    header_table = Table(header_data, colWidths=[3.4 * inch, 3.4 * inch])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 0.15 * inch))
    story.append(Table([[""]], colWidths=[6.8 * inch], style=TableStyle([("LINEBELOW", (0, 0), (-1, -1), 1.2, INDIGO)])))
    story.append(Spacer(1, 0.25 * inch))

    # --- Bill to / delivery details ---
    address_line = f"<br/>{order.shipping_address}" if order.shipping_address else ""
    bill_data = [
        [Paragraph("BILL TO", label_style), Paragraph("DELIVERY DEADLINE", right_label)],
        [
            Paragraph(
                f"<b>{order.customer_name}</b><br/>"
                f"{order.customer_email or ''}<br/>"
                f"{order.customer_phone or ''}"
                f"{address_line}",
                value_style,
            ),
            Paragraph(order.delivery_date or "Not specified", right_value),
        ],
    ]
    bill_table = Table(bill_data, colWidths=[3.4 * inch, 3.4 * inch])
    bill_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(bill_table)
    story.append(Spacer(1, 0.3 * inch))

    # --- Line items ---
    item_rows = [["Product", "SKU", "Qty", "Unit price", "Line total"]]
    for item in order.items:
        item_rows.append([
            item.product_name,
            item.sku_matched or "—",
            f"{item.quantity:g}",
            _money(item.unit_price) if item.unit_price else "—",
            _money(item.line_total) if item.line_total else "—",
        ])

    items_table = Table(item_rows, colWidths=[2.4 * inch, 1.3 * inch, 0.7 * inch, 1.2 * inch, 1.2 * inch])
    items_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INDIGO),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("FONTSIZE", (0, 1), (-1, -1), 9.5),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
        ("TOPPADDING", (0, 0), (-1, 0), 8),
        ("TOPPADDING", (0, 1), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 6),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E3DACB")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
    ]))
    story.append(items_table)
    story.append(Spacer(1, 0.2 * inch))

    # --- Totals ---
    total_rows = [
        ["", "Subtotal", _money(order.total_amount)],
        ["", "Amount received", _money(order.amount_paid)],
        ["", "Balance due", _money(order.total_amount - order.amount_paid)],
    ]
    totals_table = Table(total_rows, colWidths=[3.4 * inch, 1.9 * inch, 1.5 * inch])
    totals_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("FONTNAME", (1, 2), (-1, 2), "Helvetica-Bold"),
        ("LINEABOVE", (1, 2), (-1, 2), 1, INDIGO),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(totals_table)
    story.append(Spacer(1, 0.4 * inch))

    # --- Status footer ---
    status_note = f"Payment status: {order.payment_status.upper()}  ·  Fulfillment: {order.fulfillment_status.replace('_', ' ').upper()}"
    story.append(Paragraph(status_note, ParagraphStyle("Status", parent=styles["Normal"], textColor=MUTED, fontSize=9)))
    story.append(Spacer(1, 0.15 * inch))
    story.append(Paragraph(
        "This invoice was generated automatically by Order Desk. For questions about this order, "
        "please contact us with the Order # referenced above.",
        ParagraphStyle("Footer", parent=styles["Normal"], textColor=MUTED, fontSize=8, leading=11),
    ))

    doc.build(story)
    return buffer.getvalue()
