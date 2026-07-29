"""
Extraction layer.

Takes raw input (email body text, an Excel attachment, or a PDF attachment)
and normalizes it into a common structured schema:

{
  "customer_name": str,
  "customer_email": str | None,
  "delivery_date": str | None,
  "items": [ { "product_name": str, "quantity": float } ],
  "source": "email_text" | "excel" | "pdf"
}

This uses regex/rule-based parsing by design (see project notes: a fixed,
auditable extraction step is preferred over an autonomous agent for this
use case). A single scoped LLM call can be swapped in for parse_email_text()
without changing anything downstream — the output schema stays identical.
"""
import re
import io
import pandas as pd
import pdfplumber


QTY_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:units?|pcs?|pieces?|nos?\.?)?\s*(?:of\s+)?"
    r"([A-Za-z][A-Za-z0-9 /%-]{2,40}?)"
    r"(?=\s+and\b|\s+(?:needed|required|urgently|please|asap|immediately|soon|thanks?)\b|[,.;:]|\d|$)",
    re.IGNORECASE,
)
EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_PATTERN = re.compile(r"(?:\+91[-\s]?)?[6-9]\d{9}\b")
DATE_PATTERN = re.compile(
    r"(?:need(?:ed)? by|delivery date|deliver by|by)\s*[:\-]?\s*"
    r"([A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s*\d{4})?|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
    re.IGNORECASE,
)
CUSTOMER_PATTERN = re.compile(
    r"\b(?:from|customer|company)\b\s*[:\-]?\s*"
    r"([A-Z][A-Za-z0-9 &'-]{2,50}?)"
    r"(?=[.,:;\n]|\s+(?:please|wants|needs|urgently)\b|$)",
)

# Lines that talk about WHERE to ship or WHEN to deliver aren't order-item
# text, but the item scanner (QTY_PATTERN) can't tell that on its own — a
# "Ship to: 12 MG Road ... 769001" clause has digits and capitalized words
# that look exactly like a quantity+product pair to a naive scanner, and a
# "Need by August 5" clause looks like "5 [something]" the same way. Rather
# than dropping whole lines (which would also delete a real item that
# happens to share a line with one of these clauses — a short email is
# often one line), only the specific matched clause is blanked out.
ADDRESS_CLAUSE_PATTERN = re.compile(
    r"\b(?:ship(?:ping)?\s*to|deliver(?:y)?\s*to|address)\s*[:\-]\s*[^\n.]*",
    re.IGNORECASE,
)
STANDALONE_PIN_CODE_PATTERN = re.compile(r"\b\d{6}\b")  # Indian PIN codes are never a real order quantity


def _item_scan_text(body: str) -> str:
    """Returns body with address clauses, PIN codes, and date phrases
    blanked out — so QTY_PATTERN only ever scans text that's actually
    about order items, without losing real items that share a line with
    one of these clauses.
    """
    text = DATE_PATTERN.sub(" ", body)
    text = ADDRESS_CLAUSE_PATTERN.sub(" ", text)
    text = STANDALONE_PIN_CODE_PATTERN.sub(" ", text)
    return text


def parse_email_text(body: str, sender_name: str = None, sender_email: str = None, sender_phone: str = None) -> dict:
    """Extract structured order fields from a plain-text email body."""
    items = []
    for match in QTY_PATTERN.finditer(_item_scan_text(body)):
        qty = float(match.group(1))
        product = match.group(2).strip().rstrip(".,")
        # filter out obvious false positives (dates, phone-like numbers captured as "product")
        if len(product) < 3 or product.lower() in ("am", "pm", "the", "and"):
            continue
        items.append({"product_name": product, "quantity": qty})

    email_found = EMAIL_PATTERN.search(body)
    phone_found = PHONE_PATTERN.search(body)
    date_found = DATE_PATTERN.search(body)
    customer_found = CUSTOMER_PATTERN.search(body)

    return {
        "customer_name": (customer_found.group(1).strip() if customer_found else sender_name or "Unknown"),
        "customer_email": (email_found.group(0) if email_found else sender_email),
        "customer_phone": (phone_found.group(0) if phone_found else sender_phone),
        "delivery_date": date_found.group(1).strip() if date_found else None,
        "items": items,
        "source": "email_text",
    }


def parse_excel(file_bytes: bytes, customer_name: str = "Unknown", customer_email: str = None,
                 customer_phone: str = None) -> dict:
    """Extract order lines from an Excel/CSV attachment.

    Expects a table with columns roughly matching: product/item/description,
    quantity/qty. Column names are matched case-insensitively and fuzzily.
    """
    df = pd.read_excel(io.BytesIO(file_bytes))
    df.columns = [str(c).strip().lower() for c in df.columns]

    product_col = next((c for c in df.columns if c in ("product", "item", "description", "product name")), None)
    qty_col = next((c for c in df.columns if c in ("qty", "quantity", "units")), None)

    items = []
    if product_col and qty_col:
        for _, row in df.iterrows():
            if pd.isna(row[product_col]) or pd.isna(row[qty_col]):
                continue
            items.append({
                "product_name": str(row[product_col]).strip(),
                "quantity": float(row[qty_col]),
            })

    return {
        "customer_name": customer_name,
        "customer_email": customer_email,
        "customer_phone": customer_phone,
        "delivery_date": None,
        "items": items,
        "source": "excel",
    }


def parse_pdf(file_bytes: bytes, customer_name: str = "Unknown", customer_email: str = None,
               customer_phone: str = None) -> dict:
    """Extract order lines from a PDF attachment (purchase order / invoice style)."""
    text = ""
    tables_items = []

    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        for page in pdf.pages:
            text += (page.extract_text() or "") + "\n"
            for table in page.extract_tables():
                if not table or len(table) < 2:
                    continue
                header = [str(h).strip().lower() if h else "" for h in table[0]]
                product_idx = next((i for i, h in enumerate(header) if h in ("product", "item", "description")), None)
                qty_idx = next((i for i, h in enumerate(header) if h in ("qty", "quantity", "units")), None)
                if product_idx is None or qty_idx is None:
                    continue
                for row in table[1:]:
                    try:
                        product = str(row[product_idx]).strip()
                        qty = float(str(row[qty_idx]).strip())
                        tables_items.append({"product_name": product, "quantity": qty})
                    except (ValueError, TypeError, IndexError):
                        continue

    # Prefer structured table extraction; fall back to regex on raw text
    items = tables_items if tables_items else parse_email_text(text)["items"]

    date_found = DATE_PATTERN.search(text)
    customer_found = CUSTOMER_PATTERN.search(text)
    phone_found = PHONE_PATTERN.search(text)

    return {
        "customer_name": customer_found.group(1).strip() if customer_found else customer_name,
        "customer_email": customer_email,
        "customer_phone": phone_found.group(0) if phone_found else customer_phone,
        "delivery_date": date_found.group(1).strip() if date_found else None,
        "items": items,
        "source": "pdf",
    }


def parse_email_text_smart(body: str, sender_name: str = None, sender_email: str = None,
                             sender_phone: str = None, settings: dict = None) -> dict:
    """Chooses between AI-assisted and regex-based extraction for email BODY
    TEXT, used identically for manual entry ("New order" page) and
    automatic inbox polling — not just the automatic path. Excel and PDF
    parsing (parse_excel, parse_pdf) always stay regex-based — tables are
    already structured and don't need a model call.

    Whenever a Gemini API key is configured, AI is the PRIMARY extractor —
    regex is not a parallel "default" option sitting alongside it, it's
    the fallback used only when no key is configured, or when the AI call
    itself fails (network issue, bad key, rate limit). This matters
    because regex is brittle to phrasing changes in a way AI isn't — a
    reworded or unusually-structured email can silently mis-extract under
    regex, whereas AI generalizes across phrasing far better.
    """
    if settings and settings.get("gemini_api_key"):
        from . import ai_extraction
        ai_result = ai_extraction.extract_order_with_ai(
            subject="", body=body,
            api_key=settings["gemini_api_key"],
            model=settings.get("gemini_model", "gemini-2.0-flash"),
        )
        if ai_result.get("ok"):
            data = ai_result["data"]
            return {
                "customer_name": data.get("customer_name") or sender_name or "Unknown",
                "customer_email": data.get("customer_email") or sender_email,
                "customer_phone": data.get("customer_phone") or sender_phone,
                "shipping_address": data.get("shipping_address"),
                "delivery_date": data.get("delivery_date"),
                "items": data.get("items") or [],
                "source": "email_text_ai",
                "extraction_ai_used": True,
                "extraction_ai_error": None,
            }
        # AI call itself failed — fall through to the regex parser below as
        # a safety net. Persist the error so it's visible in the Settings
        # panel, AND surface it on the returned dict so the caller (the
        # order-processing endpoint) can log it directly on that order's
        # audit trail — a silently-swallowed error here is exactly the kind
        # of thing that leaves someone confused about why AI "isn't working"
        # when it actually failed once and nothing said so.
        ai_error = ai_result.get("error")
        if settings is not None:
            settings["last_error"] = f"AI extraction unavailable, used regex fallback: {ai_error}"
            try:
                from . import email_connector
                email_connector.save_settings(settings)
            except Exception:
                pass  # never let a settings-persistence hiccup break order processing
    else:
        ai_error = None

    result = parse_email_text(body, sender_name, sender_email, sender_phone)
    result["shipping_address"] = None
    result["extraction_ai_used"] = False
    result["extraction_ai_error"] = ai_error
    return result


def merge_extracts(*extracts: dict) -> dict:
    """Merge multiple extraction results (e.g. email body + PDF attachment)
    for the same order into one record, flagging conflicts rather than
    silently picking one value.
    """
    extracts = [e for e in extracts if e]
    if not extracts:
        return {}
    if len(extracts) == 1:
        return extracts[0]

    merged = {
        "customer_name": extracts[0]["customer_name"],
        "customer_email": next((e["customer_email"] for e in extracts if e.get("customer_email")), None),
        "customer_phone": next((e["customer_phone"] for e in extracts if e.get("customer_phone")), None),
        "shipping_address": next((e.get("shipping_address") for e in extracts if e.get("shipping_address")), None),
        "delivery_date": next((e["delivery_date"] for e in extracts if e.get("delivery_date")), None),
        "items": [],
        "source": "mixed",
        "conflicts": [],
    }

    # Combine items from all sources; flag if quantities for the same product disagree
    seen = {}
    for extract in extracts:
        for item in extract["items"]:
            key = item["product_name"].lower()
            if key in seen and seen[key]["quantity"] != item["quantity"]:
                merged["conflicts"].append({
                    "product_name": item["product_name"],
                    "values": [seen[key]["quantity"], item["quantity"]],
                })
            else:
                seen[key] = item
    merged["items"] = list(seen.values())
    return merged
