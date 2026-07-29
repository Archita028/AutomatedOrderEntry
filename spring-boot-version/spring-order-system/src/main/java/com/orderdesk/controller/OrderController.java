package com.orderdesk.controller;

import com.orderdesk.model.Order;
import com.orderdesk.model.OrderStatus;
import com.orderdesk.repository.OrderRepository;
import com.orderdesk.service.NotificationService;
import com.orderdesk.service.OrderProcessingService;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

@RestController
@RequestMapping("/orders")
@CrossOrigin(origins = "*")
public class OrderController {

    private final OrderProcessingService processingService;
    private final NotificationService notificationService;
    private final OrderRepository orderRepository;

    public OrderController(OrderProcessingService processingService,
                            NotificationService notificationService,
                            OrderRepository orderRepository) {
        this.processingService = processingService;
        this.notificationService = notificationService;
        this.orderRepository = orderRepository;
    }

    @PostMapping(value = "/process", consumes = "multipart/form-data")
    public ResponseEntity<?> processOrder(
            @RequestParam(name = "email_text", required = false) String emailText,
            @RequestParam(name = "sender_name", required = false) String senderName,
            @RequestParam(name = "sender_email", required = false) String senderEmail,
            @RequestParam(name = "excel_file", required = false) MultipartFile excelFile,
            @RequestParam(name = "pdf_file", required = false) MultipartFile pdfFile) {
        try {
            Order order = processingService.processIncomingOrder(emailText, senderName, senderEmail, excelFile, pdfFile);
            return ResponseEntity.ok(toDetailResponse(order));
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
        } catch (IOException e) {
            return ResponseEntity.internalServerError().body(Map.of("error", "Failed to read attachment: " + e.getMessage()));
        } catch (org.springframework.web.client.ResourceAccessException e) {
            return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                    .body(Map.of("error", "Extraction service unavailable. Is the Python service running on the configured port?"));
        }
    }

    @GetMapping
    public List<Map<String, Object>> listOrders() {
        return orderRepository.findAllByOrderByIdDesc().stream()
                .map(this::toSummary)
                .collect(Collectors.toList());
    }

    @GetMapping("/{id}")
    public ResponseEntity<?> getOrder(@PathVariable Long id) {
        return orderRepository.findById(id)
                .map(order -> ResponseEntity.ok(toDetailResponse(order)))
                .orElse(ResponseEntity.notFound().build());
    }

    @PostMapping(value = "/{id}/resolve", consumes = "multipart/form-data")
    public ResponseEntity<?> resolveOrder(@PathVariable Long id,
                                           @RequestParam(name = "decision") String decision,
                                           @RequestParam(name = "notes", required = false) String notes) {
        try {
            Order order = processingService.resolveOrder(id, decision, notes);
            Map<String, Object> result = new java.util.HashMap<>();
            result.put("order_id", order.getId());
            result.put("status", order.getStatus().name().toLowerCase());
            if (order.getStatus() == OrderStatus.CONFIRMED) {
                result.put("confirmation_email", notificationService.buildConfirmationEmail(order));
            }
            return ResponseEntity.ok(result);
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
        }
    }

    private Map<String, Object> toSummary(Order o) {
        Map<String, Object> m = new java.util.HashMap<>();
        m.put("id", o.getId());
        m.put("customer_name", o.getCustomerName());
        m.put("status", o.getStatus().name().toLowerCase());
        m.put("source", o.getSource());
        m.put("total_amount", o.getTotalAmount());
        m.put("delivery_date", o.getDeliveryDate());
        m.put("created_at", o.getCreatedAt().toString());
        return m;
    }

    private Map<String, Object> toDetailResponse(Order order) {
        Map<String, Object> m = new java.util.HashMap<>();
        m.put("order_id", order.getId());
        m.put("id", order.getId());
        m.put("status", order.getStatus().name().toLowerCase());
        m.put("customer_name", order.getCustomerName());
        m.put("customer_email", order.getCustomerEmail());
        m.put("source", order.getSource());
        m.put("delivery_date", order.getDeliveryDate());
        m.put("total_amount", order.getTotalAmount());
        m.put("review_notes", order.getReviewNotes());
        m.put("items", order.getItems().stream().map(i -> {
            Map<String, Object> im = new java.util.HashMap<>();
            im.put("product_name", i.getProductName());
            im.put("sku_matched", i.getSkuMatched());
            im.put("quantity", i.getQuantity());
            im.put("unit_price", i.getUnitPrice());
            im.put("line_total", i.getLineTotal());
            im.put("issue", i.getIssue());
            return im;
        }).collect(Collectors.toList()));

        if (order.getStatus() == OrderStatus.CONFIRMED) {
            m.put("confirmation_email", notificationService.buildConfirmationEmail(order));
        }
        return m;
    }
}
