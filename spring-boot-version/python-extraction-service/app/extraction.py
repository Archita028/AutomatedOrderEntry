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
    r"(?=\s+and\b|[,.;:]|\d|$)",
    re.IGNORECASE,
)
EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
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


def parse_email_text(body: str, sender_name: str = None, sender_email: str = None) -> dict:
    """Extract structured order fields from a plain-text email body."""
    items = []
    for match in QTY_PATTERN.finditer(body):
        qty = float(match.group(1))
        product = match.group(2).strip().rstrip(".,")
        # filter out obvious false positives (dates, phone-like numbers captured as "product")
        if len(product) < 3 or product.lower() in ("am", "pm", "the", "and"):
            continue
        items.append({"product_name": product, "quantity": qty})

    email_found = EMAIL_PATTERN.search(body)
    date_found = DATE_PATTERN.search(body)
    customer_found = CUSTOMER_PATTERN.search(body)

    return {
        "customer_name": (customer_found.group(1).strip() if customer_found else sender_name or "Unknown"),
        "customer_email": (email_found.group(0) if email_found else sender_email),
        "delivery_date": date_found.group(1).strip() if date_found else None,
        "items": items,
        "source": "email_text",
    }


def parse_excel(file_bytes: bytes, customer_name: str = "Unknown", customer_email: str = None) -> dict:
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
        "delivery_date": None,
        "items": items,
        "source": "excel",
    }


def parse_pdf(file_bytes: bytes, customer_name: str = "Unknown", customer_email: str = None) -> dict:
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

    return {
        "customer_name": customer_found.group(1).strip() if customer_found else customer_name,
        "customer_email": customer_email,
        "delivery_date": date_found.group(1).strip() if date_found else None,
        "items": items,
        "source": "pdf",
    }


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
