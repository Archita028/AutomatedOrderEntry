package com.orderdesk.service;

import com.orderdesk.client.ExtractionServiceClient;
import com.orderdesk.dto.ExtractionResult;
import com.orderdesk.model.Order;
import com.orderdesk.model.OrderStatus;
import com.orderdesk.repository.OrderRepository;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.util.Optional;

@Service
public class OrderProcessingService {

    private final ExtractionServiceClient extractionServiceClient;
    private final OrderValidationService validationService;
    private final NotificationService notificationService;
    private final OrderRepository orderRepository;

    public OrderProcessingService(ExtractionServiceClient extractionServiceClient,
                                   OrderValidationService validationService,
                                   NotificationService notificationService,
                                   OrderRepository orderRepository) {
        this.extractionServiceClient = extractionServiceClient;
        this.validationService = validationService;
        this.notificationService = notificationService;
        this.orderRepository = orderRepository;
    }

    /** Full pipeline: call the Python extraction service, validate, store, notify if confirmed. */
    public Order processIncomingOrder(String emailText, String senderName, String senderEmail,
                                       MultipartFile excelFile, MultipartFile pdfFile) throws IOException {
        ExtractionResult extraction = extractionServiceClient.extract(
                emailText, senderName, senderEmail, excelFile, pdfFile);

        if (extraction == null || extraction.getError() != null) {
            throw new IllegalArgumentException(
                    extraction != null ? extraction.getError() : "Extraction service returned no result");
        }

        return validationService.validateAndBuildOrder(extraction);
    }

    public Order resolveOrder(Long orderId, String decision, String notes) {
        Order order = orderRepository.findById(orderId)
                .orElseThrow(() -> new IllegalArgumentException("Order not found: " + orderId));

        if (!decision.equals("confirm") && !decision.equals("reject")) {
            throw new IllegalArgumentException("decision must be 'confirm' or 'reject'");
        }

        order.setStatus(decision.equals("confirm") ? OrderStatus.CONFIRMED : OrderStatus.REJECTED);
        if (notes != null && !notes.isBlank()) {
            String existing = order.getReviewNotes() != null ? order.getReviewNotes() + " | " : "";
            order.setReviewNotes(existing + "Resolved: " + notes);
        }
        return orderRepository.save(order);
    }
}
