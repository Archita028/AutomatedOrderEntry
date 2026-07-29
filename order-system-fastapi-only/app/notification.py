"""
Notification service — builds the text of every customer-facing email the
system sends: confirmation, rejection, and "we need to check something"
for orders that land in needs-review. Building the text is separate from
actually sending it (see mailer.py) so the content can always be previewed
in the dashboard even when auto-send is turned off.
"""
from .models import Order


def _item_lines(order: Order) -> str:
    return "\n".join(
        f"  - {item.product_name} x{item.quantity:g}"
        + (f" @ Rs.{item.unit_price:g} = Rs.{item.line_total:g}" if item.line_total else " (pending review)")
        for item in order.items
    )


def build_confirmation_email(order: Order) -> dict:
    body = (
        f"Dear {order.customer_name},\n\n"
        f"Your order #{order.id} has been confirmed.\n\n"
        f"Items:\n{_item_lines(order)}\n\n"
        f"Total: Rs.{order.total_amount:g}\n"
        f"Expected delivery: {order.delivery_date or 'to be confirmed'}\n\n"
        f"Thank you for your order.\n"
    )
    return {
        "to": order.customer_email or "(no email on file)",
        "subject": f"Order #{order.id} Confirmed",
        "body": body,
    }


def build_rejection_email(order: Order, reason: str = None) -> dict:
    reason_line = f"\nReason: {reason}\n" if reason else ""
    body = (
        f"Dear {order.customer_name},\n\n"
        f"We're sorry to let you know that we're unable to process order #{order.id} at this time.\n"
        f"{reason_line}\n"
        f"Items requested:\n{_item_lines(order)}\n\n"
        f"Please get in touch with us if you'd like to revise and resubmit this order, "
        f"or if you have any questions.\n\n"
        f"We apologize for the inconvenience.\n"
    )
    return {
        "to": order.customer_email or "(no email on file)",
        "subject": f"Order #{order.id} — Unable to Process",
        "body": body,
    }


def build_needs_review_email(order: Order) -> dict:
    """Sent when an order first lands in needs-review, so the customer
    isn't left wondering why they haven't heard back yet. Lists the
    specific issues in plain language rather than internal jargon.
    """
    issue_lines = "\n".join(
        f"  - {item.product_name}: {item.issue}"
        for item in order.items if item.issue
    )
    if order.review_notes:
        issue_lines = (issue_lines + "\n  - " + order.review_notes) if issue_lines else f"  - {order.review_notes}"
    if not issue_lines:
        issue_lines = "  - Under review by our team"

    body = (
        f"Dear {order.customer_name},\n\n"
        f"Thank you for order #{order.id}. We've received it and are reviewing a couple of details "
        f"before confirming:\n\n"
        f"{issue_lines}\n\n"
        f"Items requested:\n{_item_lines(order)}\n\n"
        f"We'll follow up shortly once this is resolved — no action is needed from you right now "
        f"unless we reach out with a question.\n\n"
        f"Thank you for your patience.\n"
    )
    return {
        "to": order.customer_email or "(no email on file)",
        "subject": f"Order #{order.id} — We're Reviewing a Few Details",
        "body": body,
    }


def build_shipping_email(order: Order) -> dict:
    """Sent when fulfillment is marked complete — the invoice PDF is
    attached alongside this at send time (see main.py), so the customer
    gets shipment notice and paperwork together.
    """
    body = (
        f"Dear {order.customer_name},\n\n"
        f"Good news — order #{order.id} has shipped.\n\n"
        f"Items:\n{_item_lines(order)}\n\n"
        f"Total: Rs.{order.total_amount:g}\n"
        f"The invoice for this order is attached to this email.\n\n"
        f"Thank you for your business.\n"
    )
    return {
        "to": order.customer_email or "(no email on file)",
        "subject": f"Order #{order.id} Has Shipped — Invoice Attached",
        "body": body,
    }
