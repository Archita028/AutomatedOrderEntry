# Automated Order Entry System — Two-Service Architecture

This is the production-shaped version of the prototype: a **Python (FastAPI)
extraction microservice** + a **Java (Spring Boot) business logic service**,
matching the original architecture plan. It's a direct port of the
single-service FastAPI prototype — same extraction logic, same validation
rules, same textile product catalog — split across two services that talk
over REST.

```
Browser (dashboard)
      │
      ▼
Spring Boot :8080   ──calls──▶   FastAPI extraction :8001
(validation, storage,                (email/Excel/PDF parsing only)
 API, notification,
 serves the dashboard)
```

**Important:** the Java code here was written carefully and mirrors the
tested Python validation logic line-for-line, but it has **not been
compiled or run** in the environment this was built in (no Maven Central
access there). Please build it locally and run through the test scenarios
below before you treat it as your primary demo — the single-service FastAPI
prototype (in the separate `order-system/` folder) has already been fully
tested end-to-end, so keep that as your fallback if you hit a build issue
you can't resolve in time.

## Prerequisites

- JDK 17 or 21
- Maven 3.8+
- Python 3.10+

## 1. Start the Python extraction service (port 8001)

```bash
cd python-extraction-service
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --port 8001
```

Verify it's up: `curl http://localhost:8001/health` should return
`{"status":"ok","service":"extraction"}`.

## 2. Start the Spring Boot service (port 8080)

In a **second terminal**:

```bash
cd spring-order-system
mvn spring-boot:run
```

First run will download dependencies (needs internet access). Once it's up,
open **http://localhost:8080** — that's the dashboard, served directly by
Spring Boot from `src/main/resources/static/index.html`.

If you see a `ResourceAccessException` / "Extraction service unavailable"
error when submitting an order, double-check the Python service (step 1) is
still running on port 8001.

## 3. Test it

Same test scenarios as the single-service prototype:

**Should auto-confirm:**
> Hi, this is Meera from Sunrise Textiles. Please process order for 50 units
> of Cotton Shirt Blue L and 30 units of Denim Jeans Black 32. Need by August 5.

**Should need review** (unknown product + over-limit quantity):
> Order from Bright Garments: 20 pieces of Nylon Jacket Green and 900 units
> of Cotton Shirt Blue L urgently.

You can also test via curl directly against Spring Boot:

```bash
curl -X POST http://localhost:8080/orders/process \
  -F "email_text=Hi, this is Meera from Sunrise Textiles. Please process order for 50 units of Cotton Shirt Blue L and 30 units of Denim Jeans Black 32. Need by August 5." \
  -F "sender_name=Sunrise Textiles"
```

## Where each piece of logic lives

| Concern | File |
|---|---|
| Email/Excel/PDF parsing | `python-extraction-service/app/extraction.py` |
| Extraction API endpoint | `python-extraction-service/app/main.py` |
| DB schema (Order, OrderItem, Product) | `spring-order-system/.../model/` |
| Catalog matching + business rules | `spring-order-system/.../service/OrderValidationService.java` |
| Confirmation email generation | `spring-order-system/.../service/NotificationService.java` |
| Calls the Python service | `spring-order-system/.../client/ExtractionServiceClient.java` |
| REST API | `spring-order-system/.../controller/` |
| Seeded catalog | `spring-order-system/.../config/CatalogSeeder.java` |

## Troubleshooting

- **`mvn` not found** — install Maven, or use your IDE's built-in Maven
  support (IntelliJ/Eclipse both bundle it).
- **Port already in use** — change `server.port` in
  `application.properties` (Spring) or the `--port` flag (uvicorn), and
  update `extraction.service.url` in `application.properties` to match if
  you change the Python port.
- **H2 database file locked** — stop any previously running instance of the
  Spring app before starting a new one; only one process can hold the H2
  file at a time.
- **CORS errors in the browser console** — shouldn't happen since the
  dashboard is served from the same origin as the API (both on :8080), but
  if you open `index.html` directly as a file instead of via
  `localhost:8080`, browsers will block the fetch calls. Always access it
  through the running Spring Boot server.

## Why this split, for your report

Python owns extraction because that's where the parsing/NLP libraries
(pandas, pdfplumber) live and where an LLM-based extraction step would
plug in later. Java/Spring Boot owns validation, storage, and the API
because that's where you want strict typing, transactional writes, and a
framework built for exactly this kind of business-rule-heavy service. See
the single-service README for the fuller discussion of why the validation
logic itself is deliberately rule-based rather than agentic.
