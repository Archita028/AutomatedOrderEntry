"""
Optional email connector — lets the owner choose to have the system poll a
real inbox automatically, instead of only using the manual "New order" form.

Uses IMAP with a Gmail "App Password" (NOT the account's real password) —
the standard, secure way to let a script read a mailbox without registering
a full OAuth app in Google Cloud Console. See the README for exact setup
steps.

This module is deliberately opt-in and disabled by default. The background
thread always runs, but does nothing unless the owner turns it on from the
Settings page — this keeps the toggle instant (no server restart needed)
rather than only checking the setting at startup.
"""
import imaplib
import smtplib
import email
import email.utils
from email.header import decode_header
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
import json
import os
import threading
import uuid
from datetime import datetime

from .extraction import parse_email_text, parse_email_text_smart, parse_excel, parse_pdf, merge_extracts
from .validation import validate_and_build_order, log_event
from .models import SessionLocal
from . import ai_classifier

BASE_DIR = os.path.dirname(os.path.dirname(__file__))
SETTINGS_PATH = os.path.join(BASE_DIR, "email_settings.json")
UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")

DEFAULT_SETTINGS = {
    "enabled": False,
    "auto_send_emails": False,
    "email_address": "",
    "app_password": "",
    "imap_server": "imap.gmail.com",
    "smtp_server": "smtp.gmail.com",
    "smtp_port": 587,
    "folder": "INBOX",
    "poll_interval_seconds": 60,
    "use_ai_detection": False,
    "use_ai_extraction": False,
    "gemini_api_key": "",
    "gemini_model": "gemini-2.0-flash",
    "last_poll_at": None,
    "last_poll_count": 0,
    "last_skip_count": 0,
    "last_ai_calls": 0,
    "last_error": None,
    "last_send_error": None,
}

_lock = threading.Lock()
_poll_thread = None
_stop_flag = threading.Event()


def load_settings() -> dict:
    if not os.path.exists(SETTINGS_PATH):
        return dict(DEFAULT_SETTINGS)
    with open(SETTINGS_PATH) as f:
        data = json.load(f)
    merged = dict(DEFAULT_SETTINGS)
    merged.update(data)
    return merged


def save_settings(settings: dict):
    with _lock:
        with open(SETTINGS_PATH, "w") as f:
            json.dump(settings, f, indent=2)


def _decode(s):
    if not s:
        return ""
    parts = decode_header(s)
    out = ""
    for text, enc in parts:
        out += text.decode(enc or "utf-8", errors="ignore") if isinstance(text, bytes) else text
    return out


def extract_body_and_attachments(msg: email.message.Message):
    """Pulls plain-text body and any file attachments out of a parsed email
    message. Split out from fetch_and_process_once() so it can be unit
    tested without a real IMAP connection.
    """
    body_text = ""
    attachments = []  # list of (filename, content_bytes)

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition") or "")

            if "attachment" in disposition or part.get_filename():
                filename = _decode(part.get_filename())
                if filename:
                    payload = part.get_payload(decode=True)
                    if payload:
                        attachments.append((filename, payload))
            elif content_type == "text/plain" and not body_text:
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    body_text = payload.decode(charset, errors="ignore")
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            body_text = payload.decode(charset, errors="ignore")

    return body_text, attachments


# Sender patterns that are almost never a real customer placing an order
_NOISE_SENDER_MARKERS = ("noreply", "no-reply", "no.reply", "notifications@", "mailer-daemon", "donotreply", "do-not-reply")

# Language that signals marketing/newsletter/system mail, not an order
_NOISE_KEYWORDS = (
    "unsubscribe", "newsletter", "% off", "sale ends", "webinar",
    "digest", "promo code", "view in browser", "privacy policy",
    "you are receiving this email because",
)

# Language that signals an actual order, when there's no attachment to go on
_ORDER_KEYWORDS = (
    "order", "purchase order", " po ", "please process", "please supply",
    "quantity", "qty", "units of", "pieces of", "consignment", "delivery of",
)

_ORDER_ATTACHMENT_EXTS = (".xlsx", ".xls", ".csv", ".pdf")


def looks_like_order(subject: str, body: str, attachments: list, from_email: str, settings: dict = None) -> tuple:
    """Decides whether an email is worth treating as an order at all. This
    is what stops a promotional/notification email from ever becoming an
    Order record — extraction and validation never even run on it.

    When a Gemini API key is configured, AI is the PRIMARY decision-maker
    for this — not a tiebreaker only consulted for leftover ambiguous
    cases. The only things that skip straight past AI are the genuinely
    unambiguous, zero-risk shortcuts: an automated ("noreply") sender, and
    the presence of an actual Excel/PDF order document attached — both are
    reliable enough on their own that asking a model would just be a
    wasted call. Everything else goes to AI.

    Keyword-based rule matching only runs as a FALLBACK — used when no
    API key is configured at all, or when the AI call itself fails
    (network issue, bad key, rate limit). It never overrides an AI answer.

    Returns (is_order: bool, reason: str, ai_used: bool, ai_error: str | None).
    """
    settings = settings or load_settings()
    ai_available = bool(settings.get("gemini_api_key"))

    from_lower = (from_email or "").lower()
    if any(marker in from_lower for marker in _NOISE_SENDER_MARKERS):
        return False, f"Sender address looks automated ({from_email})", False, None

    if attachments and any(name.lower().endswith(_ORDER_ATTACHMENT_EXTS) for name, _ in attachments):
        return True, "Has an order-type attachment (Excel/PDF)", False, None

    if ai_available:
        ai_result = ai_classifier.classify_order_email(
            subject, body, settings["gemini_api_key"], settings.get("gemini_model", "gemini-2.0-flash")
        )
        if ai_result.get("ok"):
            reason = ai_result.get("reason") or ("AI: looks like an order" if ai_result["is_order"] else "AI: does not look like an order")
            return ai_result["is_order"], reason, True, None
        # AI call itself failed (not "AI said no") — fall through to the
        # rule-based check below as a safety net, and surface the error.
        ai_error = ai_result.get("error")
    else:
        ai_error = None

    text_lower = f"{subject}\n{body}".lower()
    suffix = " (AI unavailable, used rule-based fallback)" if ai_available else ""
    if any(k in text_lower for k in _NOISE_KEYWORDS):
        return False, "Contains marketing/newsletter language" + suffix, False, ai_error
    if any(k in text_lower for k in _ORDER_KEYWORDS):
        return True, "Contains order-related language" + suffix, False, ai_error
    return False, "No order attachment and no order-related language found" + suffix, False, ai_error


def process_email_message(msg: email.message.Message, db, settings: dict = None) -> dict:
    """Runs one already-fetched email through the same extraction +
    validation pipeline as the manual form. Returns a small summary dict.
    Raises on genuine failures so the caller can log them per-message.
    """
    from_name, from_email = email.utils.parseaddr(msg.get("From"))
    subject = _decode(msg.get("Subject"))
    body_text, attachments = extract_body_and_attachments(msg)

    is_order, reason, ai_used, ai_error = looks_like_order(subject, body_text, attachments, from_email, settings)
    if not is_order:
        return {"skipped": True, "subject": subject, "from": from_email, "reason": reason, "ai_used": ai_used, "ai_error": ai_error}

    extracts = []
    email_extraction_ai_error = None
    if body_text.strip():
        email_extract = parse_email_text_smart(body_text, from_name or from_email, from_email, None, settings)
        email_extraction_ai_error = email_extract.get("extraction_ai_error")
        extracts.append(email_extract)

    attachment_filename, attachment_content = None, None
    for filename, content in attachments:
        lower = filename.lower()
        if lower.endswith((".xlsx", ".xls", ".csv")):
            extracts.append(parse_excel(content, from_name or from_email or "Unknown", from_email))
            attachment_filename, attachment_content = filename, content
        elif lower.endswith(".pdf"):
            extracts.append(parse_pdf(content, from_name or from_email or "Unknown", from_email))
            attachment_filename, attachment_content = filename, content

    if not extracts:
        return {"skipped": True, "subject": subject, "from": from_email, "reason": "No text or Excel/PDF attachment found", "ai_used": ai_used}

    merged = merge_extracts(*extracts)
    order = validate_and_build_order(db, merged)

    if email_extraction_ai_error:
        log_event(order, "AI extraction unavailable", f"Used regex fallback instead: {email_extraction_ai_error}")
        db.commit()

    if attachment_filename:
        os.makedirs(UPLOADS_DIR, exist_ok=True)
        ext = os.path.splitext(attachment_filename)[1]
        stored_path = os.path.join(UPLOADS_DIR, f"{uuid.uuid4().hex}{ext}")
        with open(stored_path, "wb") as f:
            f.write(attachment_content)
        order.attachment_filename = attachment_filename
        order.attachment_path = stored_path
        db.commit()

    return {"order_id": order.id, "subject": subject, "status": order.status, "ai_used": ai_used}


def fetch_and_process_once(settings: dict = None) -> dict:
    """Connects to the configured inbox, processes any unread emails, marks
    them read, and returns a summary. Used by both the background poller
    and the manual 'Poll now' button.
    """
    settings = settings or load_settings()
    if not settings["email_address"] or not settings["app_password"]:
        return {"error": "Email connector isn't configured yet — add an address and app password in Settings."}

    processed, skipped, errors = [], [], []

    try:
        imap = imaplib.IMAP4_SSL(settings["imap_server"])
        imap.login(settings["email_address"], settings["app_password"])
        imap.select(settings["folder"])

        status, message_ids = imap.search(None, "UNSEEN")
        if status != "OK":
            imap.logout()
            return {"error": "Could not search the inbox for unread mail."}

        db = SessionLocal()
        try:
            for msg_id in message_ids[0].split():
                try:
                    status, msg_data = imap.fetch(msg_id, "(RFC822)")
                    msg = email.message_from_bytes(msg_data[0][1])
                    result = process_email_message(msg, db, settings)
                    if result.get("skipped"):
                        skipped.append(result)
                    else:
                        processed.append(result)
                    imap.store(msg_id, "+FLAGS", "\\Seen")
                except Exception as e:
                    errors.append(f"Message {msg_id}: {e}")
        finally:
            db.close()

        imap.logout()

    except imaplib.IMAP4.error as e:
        return {"error": f"IMAP login failed — check the email address and app password. ({e})"}
    except Exception as e:
        return {"error": f"Connector error: {e}"}

    settings["last_poll_at"] = datetime.utcnow().isoformat()
    settings["last_poll_count"] = len(processed)
    settings["last_skip_count"] = len(skipped)
    settings["last_ai_calls"] = sum(1 for r in processed + skipped if r.get("ai_used"))
    ai_errors_this_run = [r["ai_error"] for r in skipped if r.get("ai_error")]
    settings["last_error"] = errors[0] if errors else (ai_errors_this_run[0] if ai_errors_this_run else None)
    save_settings(settings)

    return {"processed": processed, "skipped": skipped, "errors": errors, "checked_at": settings["last_poll_at"]}


def _poll_loop():
    while not _stop_flag.is_set():
        settings = load_settings()
        if settings["enabled"]:
            try:
                fetch_and_process_once(settings)
            except Exception:
                pass
        interval = max(30, settings.get("poll_interval_seconds", 60))
        _stop_flag.wait(interval)


def start_background_poller():
    global _poll_thread
    if _poll_thread is None or not _poll_thread.is_alive():
        _stop_flag.clear()
        _poll_thread = threading.Thread(target=_poll_loop, daemon=True)
        _poll_thread.start()


def send_email(to_addr: str, subject: str, body: str, attachment: tuple = None, settings: dict = None) -> dict:
    """Sends one email via SMTP using the configured account. Uses the same
    email_address / app_password as the IMAP connector — Gmail App
    Passwords work for both reading and sending on the same account.

    attachment, if given, is (filename, bytes, mime_subtype) e.g.
    ("invoice.pdf", pdf_bytes, "pdf") — attached to the outgoing email.

    Returns {"sent": True} on success or {"sent": False, "error": "..."}
    on failure. Never raises — callers should treat email delivery as
    best-effort and keep going regardless (an order shouldn't fail to
    process just because the outbound mail server hiccupped).
    """
    settings = settings or load_settings()
    if not settings["email_address"] or not settings["app_password"]:
        return {"sent": False, "error": "Email account not configured."}
    if not to_addr:
        return {"sent": False, "error": "No recipient email address on file."}

    try:
        msg = MIMEMultipart()
        msg["From"] = settings["email_address"]
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        if attachment:
            filename, content, subtype = attachment
            part = MIMEApplication(content, _subtype=subtype)
            part["Content-Disposition"] = f'attachment; filename="{filename}"'
            msg.attach(part)

        server = smtplib.SMTP(settings.get("smtp_server", "smtp.gmail.com"), settings.get("smtp_port", 587))
        server.starttls()
        server.login(settings["email_address"], settings["app_password"])
        server.sendmail(settings["email_address"], [to_addr], msg.as_string())
        server.quit()

        return {"sent": True}
    except Exception as e:
        settings["last_send_error"] = str(e)
        save_settings(settings)
        return {"sent": False, "error": str(e)}


def maybe_send_order_email(email_dict: dict, attachment: tuple = None) -> dict:
    """Sends email_dict (as built by notification.py) only if the owner has
    turned on auto-send. Returns a status dict either way so the caller can
    log it to the order's audit trail without needing an if/else at every
    call site.
    """
    settings = load_settings()
    if not settings.get("auto_send_emails"):
        return {"sent": False, "skipped": True, "reason": "Auto-send is turned off in Settings."}
    return send_email(email_dict["to"], email_dict["subject"], email_dict["body"], attachment=attachment, settings=settings)
