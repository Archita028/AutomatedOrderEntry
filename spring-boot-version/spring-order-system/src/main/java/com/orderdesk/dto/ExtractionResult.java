package com.orderdesk.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;

public class ExtractionResult {

    @JsonProperty("customer_name")
    private String customerName;

    @JsonProperty("customer_email")
    private String customerEmail;

    @JsonProperty("delivery_date")
    private String deliveryDate;

    private List<ExtractedItem> items;

    private String source;

    private List<ExtractedConflict> conflicts;

    private String error;

    public String getCustomerName() { return customerName; }
    public void setCustomerName(String customerName) { this.customerName = customerName; }
    public String getCustomerEmail() { return customerEmail; }
    public void setCustomerEmail(String customerEmail) { this.customerEmail = customerEmail; }
    public String getDeliveryDate() { return deliveryDate; }
    public void setDeliveryDate(String deliveryDate) { this.deliveryDate = deliveryDate; }
    public List<ExtractedItem> getItems() { return items; }
    public void setItems(List<ExtractedItem> items) { this.items = items; }
    public String getSource() { return source; }
    public void setSource(String source) { this.source = source; }
    public List<ExtractedConflict> getConflicts() { return conflicts; }
    public void setConflicts(List<ExtractedConflict> conflicts) { this.conflicts = conflicts; }
    public String getError() { return error; }
    public void setError(String error) { this.error = error; }
}
