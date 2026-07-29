# Automated Order Entry System — Prototype

A working prototype for a textile/garment wholesaler that turns customer
orders (email text, Excel attachments, PDF purchase orders) into validated,
tracked orders with minimal manual intervention.

## What this demonstrates

1. **Extraction** — reads order details out of three formats (plain email
   text, Excel/CSV tables, PDF purchase orders) into one common structure,
   including customer name, email, phone, and delivery deadline.
   `app/extraction.py`
2. **Validation** — checks each item against a product catalog: does the
   product exist, is the quantity within limits, is there enough stock, is
   this a likely duplicate. Orders that pass everything are auto-confirmed;
   anything uncertain is routed to a "needs review" queue. `app/validation.py`
3. **Storage** — orders, line items, and a saved copy of any original
   attachment are persisted (SQLite). `app/models.py`
4. **Notification** — a confirmation email is generated automatically for
   confirmed orders. `app/notification.py`
5. **Order tracking** — assignment to a team member, finance (amount
   received / balance / payment status), fulfillment status, and the
   original document, all visible per order.
6. **Inventory** — stock levels per product; orders exceeding stock are
   flagged rather than silently over-sold; confirming an order deducts
   stock. A manual override (approving a flagged order anyway) properly
   prices the item at that point.
7. **Deadline tracking** — orders past their delivery date and not yet
   completed are flagged "Overdue."
8. **Audit trail** — every order keeps a timestamped history of everything
   that happened to it.
9. **Analytics** — auto-confirm rate, revenue confirmed/collected/
   outstanding, orders by format, fulfillment breakdown, low-stock alerts.
10. **Email intake — manual or automatic, your choice** — the owner decides
    per the Settings page. Manual: paste/upload via the "New order" page.
    Automatic: the system polls a real inbox on a timer and processes new
    mail on its own. `app/email_connector.py`
11. **Order-email detection — rule-based, with optional AI for ambiguous
    cases** — a free, instant filter catches obvious spam/newsletters/
    automated senders before extraction ever runs, so promotional emails
    never become garbage order records. For emails with no clear order
    keywords and no attachment, an optional Gemini classification step can
    make the final call — only used for genuinely ambiguous cases, never
    for the clear-cut ones. `app/ai_classifier.py`
12. **Invoice generation** — a proper PDF invoice (business details, line
    items, totals, payment status) is generated for any confirmed order,
    downloadable from the order detail panel or attached automatically to
    the shipping email when fulfillment is marked complete.
    `app/invoice.py`
13. **Real email sending — off by default, owner-controlled** — confirmation,
    rejection, "we're reviewing a few details," and shipping notifications
    (with invoice attached) can be actually sent via SMTP, not just
    generated for preview. Toggle independently of the fetch mode above.
    `app/email_connector.py` (`send_email`, `maybe_send_order_email`)
14. **Dashboard** — a single-page UI with five views: Orders, New order,
    Analytics, Inventory, Settings. `static/index.html`

This is a deliberately **non-agentic, deterministic pipeline**: every
decision (product match, quantity check, confirm vs. review) is an
explicit, auditable rule rather than an autonomous model decision.

## Setup

```bash
cd order-system-fastapi-only
python3 -m venv venv
source venv/bin/activate        # on Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## Run

```bash
uvicorn app.main:app --reload --port 8000
```

Open **http://127.0.0.1:8000** — that's the dashboard. The database is
created automatically on first run, seeded with a sample textile catalog.

---

## Connecting a real inbox (optional — Automatic mode)

By default the system runs in **Manual mode**: you use the "New order" page
to paste an email or upload a file yourself. If you want to demo real
automatic email fetching, here's exactly how to connect it.

**Important — do this with a dedicated test email account, not your personal
or college email.** Create a fresh Gmail address just for this project (e.g.
`yourbusinessname.orders.demo@gmail.com`). This avoids handing inbox access
for your real mail to a student prototype, and lets you send yourself test
order emails safely.

### Step 1 — Turn on 2-Step Verification

Go to [myaccount.google.com/security](https://myaccount.google.com/security)
on the test account and turn on 2-Step Verification (required before Google
will let you generate an App Password).

### Step 2 — Generate an App Password

1. Go to [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords)
2. Give it a name like "Order Desk"
3. Google generates a 16-character password (looks like `abcd efgh ijkl mnop`)
4. Copy it — **this is not your Gmail password**, it's a separate code
   scoped only for this purpose. You can revoke it anytime from the same
   page without affecting your real password.

### Step 3 — Enter it in the dashboard

1. Open the app, go to the **Settings** tab
2. Click **Automatic**
3. Enter:
   - **Inbox email address:** the test Gmail address
   - **App password:** the 16-character code from Step 2 (spaces don't
     matter, paste it as-is)
   - Leave IMAP server as `imap.gmail.com` and folder as `INBOX`
4. Click **Save settings**
5. Click **Poll now** to test immediately, rather than waiting for the timer

### Step 4 — Send yourself a test order

From any other email account, send an email **to the test address** with
order text in the body and/or an Excel/PDF attachment — e.g.:

> Subject: Order for August stock
> Body: Hi, this is Meera from Sunrise Textiles. Please process order for
> 50 units of Cotton Shirt Blue L. Need by August 20.

Click **Poll now** again (or wait for the poll interval) — it should appear
in the Orders tab automatically, exactly like a manually-pasted order would.

### What's actually happening

The connector logs into the inbox over IMAP, looks for unread mail, runs
each one through the exact same extraction/validation code as the manual
form, marks it read, and repeats on a timer. Nothing about the core system
changes — only the trigger.

### If it doesn't connect

- **"IMAP login failed"** — double check you copied the App Password
  correctly (no real Gmail password will work here), and that 2-Step
  Verification is actually turned on for that account
- **Nothing shows up after Poll now** — make sure the test email is
  actually unread in the inbox, and that it landed in the folder you
  configured (default `INBOX`, not a label/filter that moved it elsewhere)
- **Works once, then stops** — the connector only processes *unread* mail;
  once marked read it won't be reprocessed. Send a fresh test email each time.

### Privacy note for your report

This is worth writing up explicitly: App Password access is read-scoped to
whichever account you configure — never use a real business or personal
inbox for a demo. A production deployment would need documented data
retention limits and DPDP (Digital Personal Data Protection Act, 2023)
compliant handling of customer contact details, since order emails contain
personal data. Framing this as a considered design decision, not an
afterthought, is a stronger story for evaluators than not mentioning it.

### Why AI is used here, but nowhere else in the system

Every business-critical decision in this system (does this product exist,
is there enough stock, confirm vs. reject) is a plain rule — see the
project's design notes on agentic vs. deterministic pipelines. The one
narrow exception is **"does this email look like an order at all"** — a
low-stakes filtering decision, not a business action. Getting it wrong in
either direction is cheap to recover from (a missed order can be resent; a
wrongly-skipped promotional email was never going to become a real order
either way), which is exactly the kind of decision where a model's
judgment is worth more than its unpredictability costs.

The filter is deliberately hybrid and cost-conscious:
1. **Obvious spam/automated senders** → skipped instantly, free, no AI call
2. **Marketing/newsletter language** → skipped instantly, free, no AI call
3. **Has an Excel/PDF attachment** → treated as an order instantly, free
4. **Contains explicit order language** ("order", "quantity", "PO", etc.)
   → treated as an order instantly, free
5. **Everything else (genuinely ambiguous)** → optionally asks Gemini,
   only if the owner has turned this on and provided an API key

This means AI is only ever called for the minority of emails that the free
rules can't confidently classify — not for every message in the inbox.

**Tested (with a mocked API response, since this sandbox has no network
access to Google's API):** an email reading "Can you send over 30 of the
blue cotton shirts size L by next Friday?" — no explicit order keywords,
no attachment — is correctly skipped when AI detection is off, and
correctly caught and processed when it's on. If the Gemini call fails for
any reason (bad key, network issue, rate limit), the system fails open to
the same safe rule-based skip rather than crashing or blocking the poller.

**Verify this yourself with a real key** before relying on it for a demo —
get a Gemini API key from [aistudio.google.com/apikey](https://aistudio.google.com/apikey),
paste it into Settings under "AI-assisted order detection," and test with
"Poll now" against a real ambiguous email.

---

## Invoices and email sending

- **Invoices** (`GET /orders/{id}/invoice`) are generated fresh on every
  request from live order data (so they always reflect the current total
  and payment status) — available once an order is confirmed, downloadable
  from the order detail panel, and attached automatically to the shipping
  email when fulfillment is marked "completed."
- **Real email sending** is a separate toggle from automatic fetching (in
  Settings) — off by default. When off, confirmation/rejection/review/
  shipping emails are still generated and previewable in the order detail
  panel, just not dispatched. When on, they're actually sent via SMTP using
  the same account credentials as the IMAP connector (Gmail App Passwords
  work for both). A failed send is logged to the order's audit trail with
  the actual error rather than silently failing or crashing order
  processing.

---

## Test cases

### Email-text scenarios (paste into "New order")

| # | Input | Tests | Expected result |
|---|---|---|---|
| 1 | *"Hi, this is Meera from Sunrise Textiles. Please process order for 50 units of Cotton Shirt Blue L and 30 units of Denim Jeans Black 32. Need by August 5. Call me at 9876543210."* | Clean multi-item order, phone extraction | **Confirmed** — both items priced, phone captured |
| 2 | *"Order from Bright Garments: 20 pieces of Nylon Jacket Green and 900 units of Cotton Shirt Blue L urgently."* | Unknown product + over quantity limit | **Needs review** — two separate item issues |
| 3 | *"Order from Metro Wholesale: 40 units of Silk Saree Green Free Size needed urgently."* | Insufficient stock (25 in stock) | **Needs review** — "Insufficient stock (25 available)" |
| 4 | *"Order from Old Client: 10 units of Cotton Kurta Yellow M. Need by 01/01/2025."* | Overdue deadline | Confirmed, tagged **Overdue** |
| 5 | *"Please send 0 units of Denim Jeans Blue 34."* | Invalid quantity | **Needs review** — "Invalid quantity" |
| 6 | Submit test #1's exact text twice | Duplicate detection | Second submission flagged as possible duplicate |

### Document scenarios (sample files included in `test-files/`)

| File | Tests | Expected result |
|---|---|---|
| `excel_order_clean.xlsx` | Document-only order (no email text), clean Excel parsing | **Confirmed** — Cotton Shirt White M ×60, Cotton Kurta Yellow L ×35 |
| `excel_order_unknown_product.xlsx` | Excel with one unrecognized product | **Needs review** — "Linen Blazer Navy: Product not found in catalog" |
| `excel_order_insufficient_stock.xlsx` | Excel exceeding stock | **Needs review** — "Insufficient stock (60 available)" |
| `pdf_order_clean.pdf` | PDF table extraction, document-only, customer name from PDF text | **Confirmed** — Coastal Fashions, 2 items |
| `pdf_order_overdue.pdf` | PDF with a past deadline | Confirmed, tagged **Overdue** |

To use these: go to **New order**, leave the email text box empty, and
upload the file under Excel or PDF attachment.

### Invoice and email sending

| # | Steps | Tests | Expected result |
|---|---|---|---|
| 1 | Confirm any order, open its detail panel, click "Download / Print" under Invoice | PDF invoice generation | A real PDF opens with business details, line items, totals, and payment status |
| 2 | Go to Settings, leave "Send emails automatically" **Off**, submit an order | Preview-only mode (default) | Confirmation email is generated and visible in the order detail panel, but audit trail shows no "send" event |
| 3 | Settings → turn auto-send **On** with a real Gmail address + App Password, submit an order | Real SMTP sending | Audit trail logs "Confirmation email — Sent to ...", and the email actually arrives in the customer's inbox |
| 4 | With auto-send on, reject a needs-review order with a note | Rejection email content | Customer receives an email naming the reason, not just a generic rejection |
| 5 | With auto-send on, mark a confirmed order's fulfillment as "Completed" | Shipping email + invoice attachment | Audit trail logs "Shipping email — Sent ... with invoice"; check the actual inbox for the PDF attachment |

### Email order-detection filter (rule-based + optional AI)

| # | Scenario | Tests | Expected result |
|---|---|---|---|
| 1 | Send a promotional/newsletter email to the connected test inbox, click "Poll now" | Rule-based spam filtering | Skipped — no order created; check "skipped" count in Settings |
| 2 | Send a real order email with explicit words like "order"/"quantity", click "Poll now" | Rule-based positive match | Order created normally |
| 3 | Send an order phrased ambiguously (e.g. "Can you send 30 of the blue shirts by Friday?") with AI detection **off** | Safe default | Skipped — no obvious keywords means no order is created |
| 4 | Same email as #3, with AI detection **on** and a real Gemini API key configured | AI classification catching what rules miss | Order is correctly created |



1. Submit test #3 above (insufficient stock) — lands as Needs Review, total
   shows Rs.0 since the flagged item was never priced
2. Click **Approve & confirm**
3. Total updates to the real priced amount, stock floors at 0, and the
   item's issue note gets appended with "(approved despite this by
   reviewer)" — check the History section to see this logged

### After running a few of the above

Check the **Analytics** tab — you should see a non-zero auto-confirm rate,
a mix of statuses, and (after test #3 or the Excel stock test) an entry in
the low-stock alert list. Check **Inventory** to see stock levels reflect
what's been confirmed.

---

## Project structure

```
order-system/
├── app/
│   ├── main.py             FastAPI app & all endpoints
│   ├── models.py           DB schema (Order, OrderItem, Product, OrderEvent)
│   ├── extraction.py       Email/Excel/PDF → structured order data
│   ├── validation.py       Business rules, catalog + stock matching, audit log
│   ├── notification.py     Confirmation email generation
│   └── email_connector.py  Optional IMAP inbox polling (manual/automatic toggle)
├── static/
│   └── index.html          Dashboard UI (5 views)
├── requirements.txt
└── README.md
```

## Architecture note for your report/PPT

This prototype runs everything in one Python FastAPI service to keep it
runnable without extra infrastructure. In a production design, the
extraction/AI layer and the business-rule/validation layer would typically
be split into separate services (e.g. a Python AI microservice + a Java
Spring Boot backend) — `validation.py` is written to map directly onto that
split if extended later.

## Known limitations (mention these as "future work," not gaps to hide)

- Regex-based extraction is deliberately simple/auditable; a production
  version would likely add an LLM-assisted extraction step for messier,
  less-templated emails, with the same validation layer unchanged downstream.
- No authentication/role separation (Sales/Inventory/Billing logins) — the
  dashboard is single-user for the prototype.
- The email connector, SMTP sending, and Gemini-based order detection were
  all built and unit-tested with locally-constructed/mocked data, since
  this sandbox has no network access to imap.gmail.com,
  smtp.gmail.com, or generativelanguage.googleapis.com. All three fail
  gracefully when they can't connect (confirmed by testing), but **verify
  each against real credentials before relying on them for a live demo.**
- Duplicate detection is a simple recent-order check, not time-windowed.
- App Password and Gemini API key are stored in a local plaintext JSON file
  (`email_settings.json`) for prototype simplicity — a real deployment
  would use environment variables or a secrets manager instead.
- Invoices are generated fresh on every request rather than cached/
  versioned — fine for a prototype, but a production system would likely
  snapshot the invoice at confirmation time so it doesn't silently change
  if the order is edited later.
