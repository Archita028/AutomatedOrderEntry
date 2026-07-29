package com.orderdesk.service;

import com.orderdesk.dto.ExtractedConflict;
import com.orderdesk.dto.ExtractedItem;
import com.orderdesk.dto.ExtractionResult;
import com.orderdesk.model.*;
import com.orderdesk.repository.OrderRepository;
import com.orderdesk.repository.ProductRepository;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Validation engine — builds an Order + OrderItems from an extraction
 * result, matches each free-text product mention to the catalog, checks
 * business rules, and decides CONFIRMED vs NEEDS_REVIEW.
 *
 * Every decision here is a plain if/else rule, not a model call — this is
 * a deliberate design choice (see project notes on agentic vs. deterministic
 * pipelines): order validation needs to be explainable and auditable.
 *
 * This mirrors app/validation.py from the Python prototype line-for-line
 * in logic, so behavior stays consistent between the two implementations.
 */
@Service
public class OrderValidationService {

    private static final int DUPLICATE_WINDOW_ORDERS_TO_CHECK = 20;
    private static final double FUZZY_MATCH_TOKEN_THRESHOLD = 0.5;

    private final ProductRepository productRepository;
    private final OrderRepository orderRepository;

    public OrderValidationService(ProductRepository productRepository, OrderRepository orderRepository) {
        this.productRepository = productRepository;
        this.orderRepository = orderRepository;
    }

    /** Token-overlap fuzzy match: same approach as the Python prototype's fallback matcher. */
    public Product matchProduct(String freeTextName) {
        List<Product> products = productRepository.findAll();
        Set<String> targetTokens = tokenize(freeTextName);

        Product best = null;
        double bestScore = 0.0;

        for (Product p : products) {
            Set<String> productTokens = tokenize(p.getName());
            long overlap = targetTokens.stream().filter(productTokens::contains).count();
            double score = productTokens.isEmpty() ? 0.0 : (double) overlap / productTokens.size();
            if (score > bestScore) {
                best = p;
                bestScore = score;
            }
        }
        return bestScore >= FUZZY_MATCH_TOKEN_THRESHOLD ? best : null;
    }

    private Set<String> tokenize(String s) {
        return Set.of(s.toLowerCase().split("\\s+"));
    }

    /** Simple duplicate check: same customer, same set of product names, among recent orders. */
    public boolean isLikelyDuplicate(String customerName, List<ExtractedItem> items) {
        List<Order> recent = orderRepository.findTop20ByCustomerNameOrderByIdDesc(customerName);
        if (recent.size() > DUPLICATE_WINDOW_ORDERS_TO_CHECK) {
            recent = recent.subList(0, DUPLICATE_WINDOW_ORDERS_TO_CHECK);
        }
        Set<String> incomingNames = items.stream()
                .map(i -> i.getProductName().toLowerCase())
                .collect(Collectors.toSet());

        for (Order order : recent) {
            Set<String> existingNames = order.getItems().stream()
                    .map(i -> i.getProductName().toLowerCase())
                    .collect(Collectors.toSet());
            if (!existingNames.isEmpty() && existingNames.equals(incomingNames)) {
                return true;
            }
        }
        return false;
    }

    /** Core validation step: turns an ExtractionResult into a persisted Order. */
    public Order validateAndBuildOrder(ExtractionResult extract) {
        Order order = new Order();
        order.setCustomerName(extract.getCustomerName() != null ? extract.getCustomerName() : "Unknown");
        order.setCustomerEmail(extract.getCustomerEmail());
        order.setSource(extract.getSource() != null ? extract.getSource() : "unknown");
        order.setDeliveryDate(extract.getDeliveryDate());

        boolean hasIssue = false;
        double total = 0.0;

        List<ExtractedConflict> conflicts = extract.getConflicts();
        if (conflicts != null && !conflicts.isEmpty()) {
            hasIssue = true;
        }

        List<ExtractedItem> items = extract.getItems();
        if (items == null || items.isEmpty()) {
            hasIssue = true;
            items = List.of();
        }

        for (ExtractedItem item : items) {
            Product product = matchProduct(item.getProductName());
            double qty = item.getQuantity();

            OrderItem line = new OrderItem();
            line.setProductName(item.getProductName());
            line.setQuantity(qty);

            if (product == null) {
                line.setIssue("Product not found in catalog");
                hasIssue = true;
            } else if (qty <= 0) {
                line.setIssue("Invalid quantity");
                hasIssue = true;
            } else if (qty > product.getMaxOrderQty()) {
                line.setIssue("Quantity exceeds max order limit (" + product.getMaxOrderQty() + ")");
                hasIssue = true;
            } else {
                line.setSkuMatched(product.getSku());
                line.setUnitPrice(product.getUnitPrice());
                double lineTotal = Math.round(product.getUnitPrice() * qty * 100.0) / 100.0;
                line.setLineTotal(lineTotal);
                total += lineTotal;
            }

            order.addItem(line);
        }

        if (isLikelyDuplicate(order.getCustomerName(), items)) {
            hasIssue = true;
            order.setReviewNotes("Possible duplicate of a recent order from this customer.");
        }

        if (conflicts != null && !conflicts.isEmpty()) {
            String conflictDesc = conflicts.stream()
                    .map(c -> c.getProductName() + ": conflicting quantities " + c.getValues())
                    .collect(Collectors.joining("; "));
            String prefix = order.getReviewNotes() != null ? order.getReviewNotes() + " " : "";
            order.setReviewNotes(prefix + "Conflicting values between sources: " + conflictDesc);
        }

        order.setTotalAmount(Math.round(total * 100.0) / 100.0);
        order.setStatus(hasIssue ? OrderStatus.NEEDS_REVIEW : OrderStatus.CONFIRMED);

        return orderRepository.save(order);
    }
}
