package com.orderdesk.client;

import com.orderdesk.dto.ExtractionResult;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.core.io.ByteArrayResource;

import java.io.IOException;

/**
 * Talks to the Python extraction microservice over HTTP. This is the one
 * point of contact between the two services — Spring Boot never parses
 * emails/Excel/PDF itself, it just forwards the raw input and gets back
 * structured JSON.
 */
@Component
public class ExtractionServiceClient {

    private final RestTemplate restTemplate;

    @Value("${extraction.service.url:http://localhost:8001}")
    private String extractionServiceUrl;

    public ExtractionServiceClient(RestTemplate restTemplate) {
        this.restTemplate = restTemplate;
    }

    public ExtractionResult extract(String emailText, String senderName, String senderEmail,
                                     MultipartFile excelFile, MultipartFile pdfFile) throws IOException {

        MultiValueMap<String, Object> body = new LinkedMultiValueMap<>();
        if (emailText != null && !emailText.isBlank()) body.add("email_text", emailText);
        if (senderName != null && !senderName.isBlank()) body.add("sender_name", senderName);
        if (senderEmail != null && !senderEmail.isBlank()) body.add("sender_email", senderEmail);

        if (excelFile != null && !excelFile.isEmpty()) {
            body.add("excel_file", new ByteArrayResource(excelFile.getBytes()) {
                @Override public String getFilename() { return excelFile.getOriginalFilename(); }
            });
        }
        if (pdfFile != null && !pdfFile.isEmpty()) {
            body.add("pdf_file", new ByteArrayResource(pdfFile.getBytes()) {
                @Override public String getFilename() { return pdfFile.getOriginalFilename(); }
            });
        }

        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.MULTIPART_FORM_DATA);
        HttpEntity<MultiValueMap<String, Object>> requestEntity = new HttpEntity<>(body, headers);

        return restTemplate.postForObject(extractionServiceUrl + "/extract", requestEntity, ExtractionResult.class);
    }
}
