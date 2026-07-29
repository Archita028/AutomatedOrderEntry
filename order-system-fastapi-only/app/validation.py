"""
Validation engine.

Takes a merged extraction result and turns it into an Order + OrderItems,
matching each free-text product mention against the catalog, checking
business rules, and deciding whether the order can be auto-confirmed or
needs a human to review it.

Design principle: every decision here is a plain if/else rule, not a model
call. That's deliberate — order validation needs to be explainable and
auditable (see project notes on agentic vs. deterministic pipelines).
"""
import difflib
from sqlalchemy.orm import Session
from .models import Product, Order, OrderItem, OrderEvent


def log_event(order: Order, event: str, detail: str = None):
    """Appends an audit-trail entry to the order. Relies on the same
    cascade-on-commit behavior as order.items — no separate commit needed
    here, the caller commits once.
    """
    order.events.append(OrderEvent(event=event, detail=detail))


def match_product(db: Session, free_text_name: str):
    """Fuzzy-match a free-text product mention (e.g. 'ctn shirt blue L')
    against the catalog. Returns the best Product match, or None.
    """
    products = db.query(Product).all()
    catalog_names = [p.name for p in products]
    matches = difflib.get_close_matches(free_text_name, catalog_names, n=1, cutoff=0.55)
    if not matches:
        # try token-overlap fallback for cases like "Cotton Shirt Blue Large"
        # where difflib's whole-string ratio is too strict
        target_tokens = set(free_text_name.lower().split())
        best, best_score = None, 0
        for p in products:
            p_tokens = set(p.name.lower().split())
            score = len(target_tokens & p_tokens) / max(len(p_tokens), 1)
            if score > best_score:
                best, best_score = p, score
        if best_score >= 0.5:
            return best
        return None
    matched_name = matches[0]
    return next(p for p in products if p.name == matched_name)


DUPLICATE_WINDOW_ORDERS_TO_CHECK = 20


def is_likely_duplicate(db: Session, customer_name: str, items: list) -> bool:
    """Very simple duplicate check: same customer, same set of product names,
    among the most recent orders. A production system would also window by time.
    """
    recent = (
        db.query(Order)
        .filter(Order.customer_name == customer_name)
        .order_by(Order.id.desc())
        .limit(DUPLICATE_WINDOW_ORDERS_TO_CHECK)
        .all()
    )
    incoming_names = {i["product_name"].lower() for i in items}
    for order in recent:
        existing_names = {oi.product_name.lower() for oi in order.items}
        if existing_names == incoming_names and existing_names:
            return True
    return False


def validate_and_build_order(db: Session, extract: dict) -> Order:
    """Core validation step. Builds an Order + OrderItems from an extraction
    result, flags issues per line item, and sets an overall status.
    """
    order = Order(
        customer_name=extract.get("customer_name") or "Unknown",
        customer_email=extract.get("customer_email"),
        customer_phone=extract.get("customer_phone"),
        shipping_address=extract.get("shipping_address"),
        source=extract.get("source", "unknown"),
        delivery_date=extract.get("delivery_date"),
        status="pending",
    )

    item_count = len(extract.get("items", []))
    log_event(order, "Order received", f"Arrived via {extract.get('source', 'unknown')}, {item_count} item(s)")

    has_issue = False
    total = 0.0
    conflicts = extract.get("conflicts", [])
    if conflicts:
        has_issue = True

    if not extract.get("items"):
        has_issue = True

    issues_found = []

    for item in extract.get("items", []):
        product = match_product(db, item["product_name"])
        qty = item["quantity"]
        line = OrderItem(product_name=item["product_name"], quantity=qty)

        if product is None:
            line.issue = "Product not found in catalog"
            has_issue = True
        elif qty <= 0:
            line.issue = "Invalid quantity"
            has_issue = True
        elif qty > product.max_order_qty:
            line.issue = f"Quantity exceeds max order limit ({product.max_order_qty})"
            has_issue = True
        elif qty > product.stock_qty:
            line.issue = f"Insufficient stock ({int(product.stock_qty)} available)"
            has_issue = True
        else:
            line.sku_matched = product.sku
            line.unit_price = product.unit_price
            line.line_total = round(product.unit_price * qty, 2)
            total += line.line_total

        if line.issue:
            issues_found.append(f"{item['product_name']}: {line.issue}")

        order.items.append(line)

    if is_likely_duplicate(db, order.customer_name, extract.get("items", [])):
        has_issue = True
        order.review_notes = "Possible duplicate of a recent order from this customer."
        issues_found.append("Possible duplicate order")

    if conflicts:
        conflict_desc = "; ".join(
            f"{c['product_name']}: conflicting quantities {c['values']}" for c in conflicts
        )
        order.review_notes = (order.review_notes + " " if order.review_notes else "") + \
            f"Conflicting values between sources: {conflict_desc}"
        issues_found.append("Conflicting values between sources")

    order.total_amount = round(total, 2)
    order.status = "needs_review" if has_issue else "confirmed"

    if order.status == "confirmed":
        log_event(order, "Auto-confirmed", "All items matched, in stock, and within limits")
        deduct_stock(db, order)
    else:
        log_event(order, "Flagged for review", "; ".join(issues_found) if issues_found else None)

    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def deduct_stock(db: Session, order: Order):
    """Reduces catalog stock for each confirmed line item. Called when an
    order moves to 'confirmed', whether automatically or via manual resolve.
    Floors at zero rather than going negative — in a real system this would
    instead block confirmation, but for the demo we let a human override.
    """
    for item in order.items:
        if not item.sku_matched:
            continue
        product = db.query(Product).filter(Product.sku == item.sku_matched).first()
        if product:
            product.stock_qty = max(0, product.stock_qty - int(item.quantity))


def restock_items(db: Session, order: Order):
    """Reverses deduct_stock — adds each line item's quantity back to
    catalog stock. Called when a previously CONFIRMED order is cancelled
    (rejected after the fact), so stock doesn't stay incorrectly reduced
    for an order that's no longer going out.
    """
    for item in order.items:
        if not item.sku_matched:
            continue
        product = db.query(Product).filter(Product.sku == item.sku_matched).first()
        if product:
            product.stock_qty += int(item.quantity)


def finalize_manual_approval(db: Session, order: Order):
    """Called when a human approves an order that had unresolved line-item
    issues (e.g. insufficient stock, over the max-order limit). Validation
    deliberately leaves those items unpriced — no sku_matched, no line_total
    — since they didn't pass the rules. A manual approval is an explicit
    human override, so this fills in pricing for any item that does match a
    real catalog product (clearing the issue, since a person has now signed
    off on it), recomputes the order total, and deducts stock.
    """
    total = 0.0
    for item in order.items:
        if not item.sku_matched:
            product = match_product(db, item.product_name)
            if product:
                item.sku_matched = product.sku
                item.unit_price = product.unit_price
                item.line_total = round(product.unit_price * item.quantity, 2)
                item.issue = (item.issue or "") + " (approved despite this by reviewer)"
        if item.line_total:
            total += item.line_total
    order.total_amount = round(total, 2)
    deduct_stock(db, order)
