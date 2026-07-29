"""
AI-assisted order field extraction — a SEPARATE, optional upgrade from the
classifier in ai_classifier.py. That module only answers "is this an
order?"; this one actually pulls out the fields (customer name, contact
details, delivery date, shipping address, line items) when the owner has
turned it on.

This is used in place of the regex parser in extraction.py for email BODY
TEXT only — Excel and PDF stay rule-based, since tables are already
structured and don't benefit from a model call. If the API call fails or
returns something unparseable, the caller falls back to the regex parser
rather than losing the order.
"""
import json
import requests

GEMINI_ENDPOINT_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

EXTRACT_PROMPT = """You are extracting structured order data from a customer email for a \
textile/garment wholesaler. Read the email below and extract exactly what is stated — \
never invent a value that isn't present.

Respond with ONLY a JSON object, no other text, in this exact shape:
{{
  "customer_name": "string or null",
  "customer_email": "string or null",
  "customer_phone": "string or null",
  "delivery_date": "string or null (as written, e.g. 'August 5' or '15/08/2026')",
  "shipping_address": "string or null",
  "items": [ {{"product_name": "string", "quantity": number}} ]
}}

Rules:
- If a field is not mentioned in the email, use null (or an empty items list) — do not guess.
- "items" should list every distinct product and quantity mentioned, in the order they appear.
- Keep product_name as the customer described it (e.g. "blue cotton shirts size L") — don't invent a SKU or catalog name.

Subject: {subject}

Body:
{body}
"""


def extract_order_with_ai(subject: str, body: str, api_key: str, model: str = "gemini-2.0-flash", timeout: int = 15) -> dict:
    """Calls Gemini to extract order fields from email body text. Returns:
      {"ok": True, "data": {...}}   on a clean success, data matching the
                                     same schema as extraction.parse_email_text()
      {"ok": False, "error": str}   on any failure

    Callers should treat ok=False as "couldn't get an AI answer" and fall
    back to the regex parser — never as "no order data."
    """
    if not api_key:
        return {"ok": False, "error": "No Gemini API key configured."}

    prompt = EXTRACT_PROMPT.format(subject=subject[:300], body=body[:4000])
    url = GEMINI_ENDPOINT_TEMPLATE.format(model=model, api_key=api_key)
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
    }

    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)

        items = []
        for item in parsed.get("items") or []:
            try:
                items.append({
                    "product_name": str(item["product_name"]).strip(),
                    "quantity": float(item["quantity"]),
                })
            except (KeyError, TypeError, ValueError):
                continue

        return {
            "ok": True,
            "data": {
                "customer_name": parsed.get("customer_name") or None,
                "customer_email": parsed.get("customer_email") or None,
                "customer_phone": parsed.get("customer_phone") or None,
                "delivery_date": parsed.get("delivery_date") or None,
                "shipping_address": parsed.get("shipping_address") or None,
                "items": items,
            },
        }
    except requests.exceptions.RequestException as e:
        return {"ok": False, "error": f"Gemini API request failed: {e}"}
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        return {"ok": False, "error": f"Unexpected Gemini response format: {e}"}
