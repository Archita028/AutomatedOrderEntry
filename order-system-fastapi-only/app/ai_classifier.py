"""
AI-based order-email classification — an optional, opt-in upgrade to the
rule-based pre-filter in email_connector.py.

Design: this is deliberately the ONLY place in the system that calls out
to a generative model, and it's used for exactly one narrow, low-stakes
decision: "does this email look like an order, yes or no." It never
extracts order data, never decides confirm/reject, and never touches
money — those stay fully rule-based (see validation.py). If the API call
fails for any reason, this fails open to the rule-based keyword check
rather than blocking a legitimate order or crashing the poller.
"""
import json
import requests

GEMINI_ENDPOINT_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

CLASSIFY_PROMPT = """You are a filter for a small business's order-intake inbox. \
Decide whether the email below is a customer placing/inquiring about a purchase order \
(products, quantities, delivery requests, purchase orders, invoices to fulfill) — \
as opposed to marketing, newsletters, internal chatter, spam, or unrelated correspondence.

Respond with ONLY a JSON object, no other text, in this exact shape:
{{"is_order": true or false, "reason": "one short sentence explaining why"}}

Subject: {subject}

Body:
{body}
"""


def classify_order_email(subject: str, body: str, api_key: str, model: str = "gemini-2.0-flash", timeout: int = 12) -> dict:
    """Calls Gemini to classify one email. Returns:
      {"ok": True, "is_order": bool, "reason": str}   on a clean success
      {"ok": False, "error": str}                      on any failure

    Callers should treat ok=False as "couldn't get an AI answer" and fall
    back to the rule-based keyword check — never as "not an order."
    """
    if not api_key:
        return {"ok": False, "error": "No Gemini API key configured."}

    prompt = CLASSIFY_PROMPT.format(subject=subject[:300], body=body[:2000])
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
        return {"ok": True, "is_order": bool(parsed.get("is_order")), "reason": parsed.get("reason", "")}
    except requests.exceptions.RequestException as e:
        return {"ok": False, "error": f"Gemini API request failed: {e}"}
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        return {"ok": False, "error": f"Unexpected Gemini response format: {e}"}
