"""
Automated Order Entry System — main API.

Endpoints:
  POST /orders/process          -> full pipeline: extract + validate + store (+ mock notify)
  GET  /orders                  -> list all orders (order-tracker summary)
  GET  /orders/{id}             -> order detail incl. line items + audit trail
  POST /orders/{id}/resolve     -> human resolves a needs_review order
  POST /orders/{id}/assign      -> assign the order to a team member
  POST /orders/{id}/payment     -> record a payment / update payment status
  POST /orders/{id}/fulfillment -> update fulfillment (shipped/completed) status
  GET  /orders/{id}/document    -> download the original order document, if one was attached
  GET  /catalog                 -> product catalog, incl. stock levels
  GET  /analytics                -> summary stats for the whole order queue
  GET  /settings/email          -> current email-connector configuration
  POST /settings/email          -> save email-connector settings (manual/automatic toggle)
  POST /settings/email/poll-now -> manually trigger one inbox check
"""
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime
from dateutil import parser as date_parser
import os
import uuid

from .models import init_db, get_db, Order, Product
from .extraction import parse_email_text, parse_email_text_smart, parse_excel, parse_pdf, merge_extracts
from .validation import validate_and_build_order, finalize_manual_approval, restock_items, log_event
from .notification import build_confirmation_email, build_rejection_email, build_needs_review_email, build_shipping_email
from .invoice import generate_invoice_pdf
from . import email_connector

app = FastAPI(title="Automated Order Entry System")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

init_db()
email_connector.start_background_poller()

BASE_DIR = os.path.dirname(os.path.dirname(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOADS_DIR, exist_ok=True)

PAYMENT_STATUSES = {"unpaid", "partial", "paid"}
FULFILLMENT_STATUSES = {"not_started", "in_progress", "completed"}


@app.get("/")
def root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _save_attachment(upload: UploadFile, content: bytes) -> tuple[str, str]:
    """Saves an uploaded attachment to disk with a unique name, returns
    (original_filename, stored_path) so the order can link back to it."""
    ext = os.path.splitext(upload.filename or "")[1]
    stored_name = f"{uuid.uuid4().hex}{ext}"
    stored_path = os.path.join(UPLOADS_DIR, stored_name)
    with open(stored_path, "wb") as f:
        f.write(content)
    return upload.filename or stored_name, stored_path


def _is_overdue(order: Order) -> bool:
    """Best-effort check: is the delivery deadline in the past, for an
    order that isn't finished yet? Deadlines are free-text extracted from
    emails, so parsing can fail — in that case we simply don't flag it
    rather than guessing.
    """
    if not order.delivery_date or order.fulfillment_status == "completed" or order.status == "rejected":
        return False
    try:
        deadline = date_parser.parse(order.delivery_date, fuzzy=True, default=datetime.utcnow())
        return deadline.date() < datetime.utcnow().date()
    except (ValueError, OverflowError):
        return False


def _item_dict(i):
    return {
        "product_name": i.product_name,
        "sku_matched": i.sku_matched,
        "quantity": i.quantity,
        "unit_price": i.unit_price,
        "line_total": i.line_total,
        "issue": i.issue,
    }


def _order_detail(order: Order) -> dict:
    total_qty = sum(i.quantity for i in order.items)
    return {
        "id": order.id,
        "order_id": order.id,
        "customer_name": order.customer_name,
        "customer_email": order.customer_email,
        "customer_phone": order.customer_phone,
        "shipping_address": order.shipping_address,
        "status": order.status,
        "source": order.source,
        "delivery_date": order.delivery_date,
        "is_overdue": _is_overdue(order),
        "total_amount": order.total_amount,
        "total_quantity": total_qty,
        "review_notes": order.review_notes,
        "owner_notes": order.owner_notes,
        "created_at": order.created_at.isoformat(),
        "assigned_to": order.assigned_to,
        "payment_status": order.payment_status,
        "amount_paid": order.amount_paid,
        "balance_due": round(order.total_amount - order.amount_paid, 2),
        "fulfillment_status": order.fulfillment_status,
        "attachment_filename": order.attachment_filename,
        "has_document": order.attachment_path is not None,
        "items": [_item_dict(i) for i in order.items],
        "history": [
            {"event": e.event, "detail": e.detail, "timestamp": e.timestamp.isoformat()}
            for e in order.events
        ],
    }


def _send_and_log(db: Session, order: Order, email_dict: dict, event_label: str, attach_invoice: bool = False):
    """Sends email_dict if auto-send is enabled, logs what happened either
    way. Never raises — a mail server hiccup shouldn't break order
    processing.
    """
    attachment = None
    if attach_invoice:
        try:
            pdf_bytes = generate_invoice_pdf(order)
            attachment = (f"invoice_order_{order.id}.pdf", pdf_bytes, "pdf")
        except Exception as e:
            log_event(order, "Invoice attach failed", str(e))

    result = email_connector.maybe_send_order_email(email_dict, attachment=attachment)
    if result.get("sent"):
        log_event(order, event_label, f"Sent to {email_dict['to']}" + (" with invoice" if attachment else ""))
    elif result.get("skipped"):
        pass  # auto-send is off — nothing to log, this is the normal manual-mode path
    else:
        log_event(order, f"{event_label} — send failed", result.get("error"))
    db.commit()


@app.get("/catalog")
def get_catalog(db: Session = Depends(get_db)):
    products = db.query(Product).order_by(Product.name).all()
    return [
        {
            "id": p.id, "sku": p.sku, "name": p.name, "unit_price": p.unit_price,
            "max_order_qty": p.max_order_qty, "stock_qty": p.stock_qty,
        }
        for p in products
    ]


@app.post("/catalog")
def create_product(
    sku: str = Form(...),
    name: str = Form(...),
    unit_price: float = Form(...),
    max_order_qty: int = Form(...),
    stock_qty: int = Form(0),
    db: Session = Depends(get_db),
):
    """Adds a new product to the catalog — the inventory tab's 'Add product' form."""
    sku = sku.strip()
    name = name.strip()
    if not sku or not name:
        raise HTTPException(400, "SKU and name are required.")
    if unit_price < 0 or max_order_qty < 0 or stock_qty < 0:
        raise HTTPException(400, "Price, max order quantity, and stock cannot be negative.")
    if db.query(Product).filter(Product.sku == sku).first():
        raise HTTPException(400, f"A product with SKU '{sku}' already exists.")

    product = Product(sku=sku, name=name, unit_price=unit_price, max_order_qty=max_order_qty, stock_qty=stock_qty)
    db.add(product)
    db.commit()
    db.refresh(product)
    return {"id": product.id, "sku": product.sku, "name": product.name,
            "unit_price": product.unit_price, "max_order_qty": product.max_order_qty,
            "stock_qty": product.stock_qty}


@app.post("/catalog/{product_id}")
def update_product(
    product_id: int,
    unit_price: Optional[float] = Form(None),
    max_order_qty: Optional[int] = Form(None),
    stock_qty: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    """Updates price, order limit, and/or stock on hand for an existing
    product — used by the inventory tab's inline edit controls. Any field
    left out is unchanged.
    """
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(404, "Product not found")

    if unit_price is not None:
        if unit_price < 0:
            raise HTTPException(400, "Price cannot be negative.")
        product.unit_price = unit_price
    if max_order_qty is not None:
        if max_order_qty < 0:
            raise HTTPException(400, "Max order quantity cannot be negative.")
        product.max_order_qty = max_order_qty
    if stock_qty is not None:
        if stock_qty < 0:
            raise HTTPException(400, "Stock quantity cannot be negative.")
        product.stock_qty = stock_qty

    db.commit()
    db.refresh(product)
    return {"id": product.id, "sku": product.sku, "name": product.name,
            "unit_price": product.unit_price, "max_order_qty": product.max_order_qty,
            "stock_qty": product.stock_qty}


@app.get("/analytics")
def get_analytics(db: Session = Depends(get_db)):
    orders = db.query(Order).all()
    total = len(orders)
    confirmed = [o for o in orders if o.status == "confirmed"]
    needs_review = [o for o in orders if o.status == "needs_review"]
    rejected = [o for o in orders if o.status == "rejected"]

    auto_confirmed = [
        o for o in confirmed
        if any(e.event == "Auto-confirmed" for e in o.events)
    ]

    by_source = {}
    for o in orders:
        by_source[o.source] = by_source.get(o.source, 0) + 1

    overdue_count = sum(1 for o in orders if _is_overdue(o))

    revenue_confirmed = round(sum(o.total_amount for o in confirmed), 2)
    revenue_collected = round(sum(o.amount_paid for o in orders), 2)
    revenue_outstanding = round(revenue_confirmed - revenue_collected, 2)

    low_stock = [
        {"sku": p.sku, "name": p.name, "stock_qty": p.stock_qty}
        for p in db.query(Product).all() if p.stock_qty < 50
    ]

    return {
        "total_orders": total,
        "confirmed_count": len(confirmed),
        "needs_review_count": len(needs_review),
        "rejected_count": len(rejected),
        "auto_confirm_rate": round(len(auto_confirmed) / total * 100, 1) if total else 0.0,
        "orders_by_format": by_source,
        "overdue_count": overdue_count,
        "revenue_confirmed": revenue_confirmed,
        "revenue_collected": revenue_collected,
        "revenue_outstanding": revenue_outstanding,
        "low_stock_products": low_stock,
        "fulfillment_breakdown": {
            status: sum(1 for o in orders if o.fulfillment_status == status)
            for status in FULFILLMENT_STATUSES
        },
    }


@app.post("/orders/process")
async def process_order(
    email_text: Optional[str] = Form(None),
    sender_name: Optional[str] = Form(None),
    sender_email: Optional[str] = Form(None),
    sender_phone: Optional[str] = Form(None),
    excel_file: Optional[UploadFile] = File(None),
    pdf_file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    """Simulates an incoming email: optional body text + optional Excel/PDF
    attachments. Runs extraction on whatever is present, merges results,
    validates (incl. stock check), stores the order (plus a copy of the
    original document, if any), and returns it with a confirmation email
    if auto-confirmed. If auto-send is on in Settings, the appropriate
    email (confirmation, or "we're reviewing a few details" for needs-review)
    is actually sent — otherwise it's generated for preview only.
    """
    extracts = []
    attachment_filename, attachment_path = None, None
    email_settings = email_connector.load_settings()
    email_extraction_ai_error = None

    if email_text:
        email_extract = parse_email_text_smart(email_text, sender_name, sender_email, sender_phone, email_settings)
        email_extraction_ai_error = email_extract.get("extraction_ai_error")
        extracts.append(email_extract)

    if excel_file is not None:
        content = await excel_file.read()
        extracts.append(parse_excel(content, sender_name or "Unknown", sender_email, sender_phone))
        attachment_filename, attachment_path = _save_attachment(excel_file, content)

    if pdf_file is not None:
        content = await pdf_file.read()
        extracts.append(parse_pdf(content, sender_name or "Unknown", sender_email, sender_phone))
        attachment_filename, attachment_path = _save_attachment(pdf_file, content)

    if not extracts:
        raise HTTPException(400, "Provide at least one of: email_text, excel_file, pdf_file")

    merged = merge_extracts(*extracts)
    order = validate_and_build_order(db, merged)

    if email_extraction_ai_error:
        log_event(order, "AI extraction unavailable", f"Used regex fallback instead: {email_extraction_ai_error}")
        db.commit()

    if attachment_filename:
        order.attachment_filename = attachment_filename
        order.attachment_path = attachment_path
        db.commit()
        db.refresh(order)

    result = _order_detail(order)
    if order.status == "confirmed":
        email_dict = build_confirmation_email(order)
        result["confirmation_email"] = email_dict
        _send_and_log(db, order, email_dict, "Confirmation email", attach_invoice=True)
    elif order.status == "needs_review":
        email_dict = build_needs_review_email(order)
        result["review_email"] = email_dict
        _send_and_log(db, order, email_dict, "Review notice email")

    result["history"] = [
        {"event": e.event, "detail": e.detail, "timestamp": e.timestamp.isoformat()}
        for e in order.events
    ]
    return result


@app.get("/orders")
def list_orders(db: Session = Depends(get_db)):
    orders = db.query(Order).order_by(Order.id.desc()).all()
    return [
        {
            "id": o.id,
            "customer_name": o.customer_name,
            "status": o.status,
            "source": o.source,
            "total_amount": o.total_amount,
            "total_quantity": sum(i.quantity for i in o.items),
            "delivery_date": o.delivery_date,
            "is_overdue": _is_overdue(o),
            "created_at": o.created_at.isoformat(),
            "assigned_to": o.assigned_to,
            "payment_status": o.payment_status,
            "fulfillment_status": o.fulfillment_status,
        }
        for o in orders
    ]


@app.get("/orders/{order_id}")
def get_order(order_id: int, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    result = _order_detail(order)
    if order.status == "confirmed":
        result["confirmation_email"] = build_confirmation_email(order)
    elif order.status == "needs_review":
        result["review_email"] = build_needs_review_email(order)
    elif order.status == "rejected":
        result["rejection_email"] = build_rejection_email(order, order.review_notes)
    return result


@app.get("/orders/{order_id}/invoice")
def get_order_invoice(order_id: int, db: Session = Depends(get_db)):
    """Generates and returns a PDF invoice — meant to ship alongside the
    goods once an order is confirmed. Generated fresh on each request so
    it always reflects the current total/payment status.
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    if order.status != "confirmed":
        raise HTTPException(400, "Invoices are only available for confirmed orders.")
    pdf_bytes = generate_invoice_pdf(order)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="invoice_order_{order.id}.pdf"'},
    )


@app.get("/orders/{order_id}/document")
def get_order_document(order_id: int, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    if not order.attachment_path or not os.path.exists(order.attachment_path):
        raise HTTPException(404, "No original document is attached to this order")
    return FileResponse(order.attachment_path, filename=order.attachment_filename)


@app.post("/orders/{order_id}/resolve")
def resolve_order(order_id: int, decision: str = Form(...), notes: Optional[str] = Form(None), db: Session = Depends(get_db)):
    """Applies an Accept/Reject decision to an order — usable from ANY
    current status (Needs Review, Confirmed, or Rejected), not only
    Needs Review. This makes the buttons double as "cancel a confirmed
    order" and "reverse a rejection," which is why the stock accounting
    below is transition-aware rather than a single fixed action:

      needs_review -> confirmed  : price+deduct stock (finalize_manual_approval)
      needs_review -> rejected   : just mark rejected, nothing was ever deducted
      confirmed    -> confirmed  : no-op (clicking Approve again shouldn't double-deduct)
      confirmed    -> rejected   : CANCELLATION — restock what was deducted
      rejected     -> confirmed  : re-approval — price+deduct stock, same as first-time approval
      rejected     -> rejected   : no-op
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    if decision not in ("confirm", "reject"):
        raise HTTPException(400, "decision must be 'confirm' or 'reject'")

    previous_status = order.status
    target_status = "confirmed" if decision == "confirm" else "rejected"

    if previous_status == target_status:
        # Idempotent no-op: re-clicking the same decision shouldn't
        # re-deduct stock or re-send an email.
        return _order_detail(order)

    if notes:
        order.review_notes = ((order.review_notes or "") + f" | Resolved: {notes}").strip()

    if target_status == "confirmed":
        # Covers needs_review -> confirmed AND rejected -> confirmed —
        # both cases need pricing finalized and stock deducted, since
        # neither a needs_review nor a rejected order has had stock taken yet.
        finalize_manual_approval(db, order)
        order.status = "confirmed"
        event_label = "Re-approved" if previous_status == "rejected" else "Manually approved"
        log_event(order, event_label, notes or "Approved after review")
    else:
        if previous_status == "confirmed":
            # Cancelling a confirmed order — give the stock back.
            restock_items(db, order)
            log_event(order, "Cancelled", notes or "Confirmed order cancelled and stock restored")
        else:
            log_event(order, "Rejected", notes or "Rejected after review")
        order.status = "rejected"

    db.commit()
    db.refresh(order)

    result = _order_detail(order)
    if order.status == "confirmed":
        email_dict = build_confirmation_email(order)
        result["confirmation_email"] = email_dict
        _send_and_log(db, order, email_dict, "Confirmation email", attach_invoice=True)
    else:
        email_dict = build_rejection_email(order, notes)
        result["rejection_email"] = email_dict
        _send_and_log(db, order, email_dict, "Rejection email")

    db.refresh(order)
    result["history"] = [
        {"event": e.event, "detail": e.detail, "timestamp": e.timestamp.isoformat()}
        for e in order.events
    ]
    return result


@app.post("/orders/{order_id}/assign")
def assign_order(order_id: int, assignee: str = Form(...), db: Session = Depends(get_db)):
    """Assigns the order to a team member (Sales/Inventory/Billing staff)."""
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    order.assigned_to = assignee.strip()
    log_event(order, "Assigned", f"Assigned to {assignee.strip()}")
    db.commit()
    db.refresh(order)
    return _order_detail(order)


@app.post("/orders/{order_id}/notes")
def update_owner_notes(order_id: int, note: str = Form(""), db: Session = Depends(get_db)):
    """Saves a free-text comment the owner adds manually about the order —
    separate from review_notes, which is auto-generated by the validation/
    resolve flow. This is a single editable field, not an append-only log
    (the audit trail already covers the timestamped history)."""
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    order.owner_notes = note.strip() or None
    log_event(order, "Note updated", None)
    db.commit()
    db.refresh(order)
    return _order_detail(order)


@app.post("/orders/{order_id}/payment")
def update_payment(
    order_id: int,
    amount_paid: Optional[float] = Form(None),
    payment_status: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """Finance section: record how much has been paid and/or set the payment
    status directly. If only an amount is given, status is inferred
    (paid / partial / unpaid) from how it compares to the order total.
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")

    if amount_paid is not None:
        if amount_paid < 0:
            raise HTTPException(400, "amount_paid cannot be negative")
        order.amount_paid = amount_paid
        if payment_status is None:
            if amount_paid <= 0:
                order.payment_status = "unpaid"
            elif amount_paid >= order.total_amount:
                order.payment_status = "paid"
            else:
                order.payment_status = "partial"
        log_event(order, "Payment recorded", f"Rs.{amount_paid:g} received (status: {order.payment_status})")

    if payment_status is not None:
        if payment_status not in PAYMENT_STATUSES:
            raise HTTPException(400, f"payment_status must be one of {sorted(PAYMENT_STATUSES)}")
        order.payment_status = payment_status
        if amount_paid is None:
            log_event(order, "Payment status updated", payment_status)

    db.commit()
    db.refresh(order)
    return _order_detail(order)


@app.post("/orders/{order_id}/fulfillment")
def update_fulfillment(order_id: int, fulfillment_status: str = Form(...), db: Session = Depends(get_db)):
    """Marks whether the order is not started / in progress / completed —
    tracked separately from the validation status, since a confirmed order
    can still be awaiting dispatch. Marking it 'completed' (shipped) sends
    a shipping notification with the invoice attached, if auto-send is on —
    this is the "ship with invoice" moment.
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    if fulfillment_status not in FULFILLMENT_STATUSES:
        raise HTTPException(400, f"fulfillment_status must be one of {sorted(FULFILLMENT_STATUSES)}")
    was_completed = order.fulfillment_status == "completed"
    order.fulfillment_status = fulfillment_status
    log_event(order, "Fulfillment updated", fulfillment_status.replace("_", " "))
    db.commit()
    db.refresh(order)

    result = _order_detail(order)
    if fulfillment_status == "completed" and not was_completed and order.status == "confirmed":
        email_dict = build_shipping_email(order)
        result["shipping_email"] = email_dict
        _send_and_log(db, order, email_dict, "Shipping email", attach_invoice=True)
        db.refresh(order)
        result["history"] = [
            {"event": e.event, "detail": e.detail, "timestamp": e.timestamp.isoformat()}
            for e in order.events
        ]
    return result


# ---------------------------------------------------------------------------
# Email connector settings — lets the owner choose manual vs. automatic
# intake. Disabled by default; nothing here runs unless explicitly enabled.
# ---------------------------------------------------------------------------

@app.get("/settings/email")
def get_email_settings():
    settings = email_connector.load_settings()
    masked = dict(settings)
    masked["app_password"] = "•" * 12 if settings.get("app_password") else ""
    masked["gemini_api_key"] = "•" * 12 if settings.get("gemini_api_key") else ""
    masked["is_configured"] = bool(settings.get("email_address") and settings.get("app_password"))
    return masked


@app.post("/settings/email")
def update_email_settings(
    enabled: bool = Form(...),
    auto_send_emails: bool = Form(False),
    email_address: Optional[str] = Form(None),
    app_password: Optional[str] = Form(None),
    imap_server: Optional[str] = Form(None),
    smtp_server: Optional[str] = Form(None),
    smtp_port: Optional[int] = Form(None),
    folder: Optional[str] = Form(None),
    poll_interval_seconds: Optional[int] = Form(None),
    use_ai_detection: bool = Form(False),
    use_ai_extraction: bool = Form(False),
    gemini_api_key: Optional[str] = Form(None),
    gemini_model: Optional[str] = Form(None),
):
    """Saves the connector configuration. app_password and gemini_api_key
    are optional on updates — leave blank to keep whatever's already
    stored, so the owner isn't forced to re-type secrets every time they
    flip a toggle.

    Note: use_ai_detection/use_ai_extraction are kept for backward
    compatibility but no longer gate anything — as of this version, simply
    having a Gemini API key configured is enough for AI to be used as the
    primary classifier and extractor everywhere (manual and automatic),
    with regex/rules only as the fallback if the API call itself fails.
    """
    settings = email_connector.load_settings()
    settings["enabled"] = enabled
    settings["auto_send_emails"] = auto_send_emails
    settings["use_ai_detection"] = use_ai_detection
    settings["use_ai_extraction"] = use_ai_extraction
    if email_address is not None:
        settings["email_address"] = email_address.strip()
    if app_password:
        settings["app_password"] = app_password
    if imap_server:
        settings["imap_server"] = imap_server.strip()
    if smtp_server:
        settings["smtp_server"] = smtp_server.strip()
    if smtp_port:
        settings["smtp_port"] = smtp_port
    if folder:
        settings["folder"] = folder.strip()
    if poll_interval_seconds:
        settings["poll_interval_seconds"] = max(30, poll_interval_seconds)
    if gemini_api_key:
        settings["gemini_api_key"] = gemini_api_key.strip()
    if gemini_model:
        settings["gemini_model"] = gemini_model.strip()

    if enabled and not (settings["email_address"] and settings["app_password"]):
        raise HTTPException(400, "Add an email address and app password before enabling automatic fetching.")

    email_connector.save_settings(settings)
    result = dict(settings)
    result["app_password"] = "•" * 12 if settings.get("app_password") else ""
    result["gemini_api_key"] = "•" * 12 if settings.get("gemini_api_key") else ""
    return result


@app.post("/settings/email/poll-now")
def poll_email_now():
    """Manually triggers one fetch cycle immediately — useful for testing
    the connector without waiting for the background interval."""
    result = email_connector.fetch_and_process_once()
    return result
