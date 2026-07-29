package com.orderdesk.service;

import com.orderdesk.model.Order;
import com.orderdesk.model.OrderItem;
import org.springframework.stereotype.Service;

import java.util.Map;
import java.util.stream.Collectors;

/**
 * In production this would send real email via JavaMailSender/SMTP. For the
 * prototype it builds the confirmation message and returns it, which is
 * enough to demo the behavior without real mail credentials.
 */
@Service
public class NotificationService {

    public Map<String, String> buildConfirmationEmail(Order order) {
        String lines = order.getItems().stream()
                .map(this::formatLine)
                .collect(Collectors.joining("\n"));

        String body = String.format(
                "Dear %s,%n%nYour order #%d has been confirmed.%n%nItems:%n%s%n%n" +
                "Total: Rs.%s%nExpected delivery: %s%n%nThank you for your order.%n",
                order.getCustomerName(), order.getId(), lines,
                formatMoney(order.getTotalAmount()),
                order.getDeliveryDate() != null ? order.getDeliveryDate() : "to be confirmed"
        );

        return Map.of(
                "to", order.getCustomerEmail() != null ? order.getCustomerEmail() : "(no email on file)",
                "subject", "Order #" + order.getId() + " Confirmed",
                "body", body
        );
    }

    private String formatLine(OrderItem item) {
        String base = String.format("  - %s x%s", item.getProductName(), formatQty(item.getQuantity()));
        if (item.getLineTotal() != null) {
            return base + String.format(" @ Rs.%s = Rs.%s", formatMoney(item.getUnitPrice()), formatMoney(item.getLineTotal()));
        }
        return base + " (unpriced)";
    }

    private String formatMoney(double v) {
        return v == Math.floor(v) ? String.valueOf((long) v) : String.valueOf(v);
    }

    private String formatQty(double v) {
        return v == Math.floor(v) ? String.valueOf((long) v) : String.valueOf(v);
    }
}
