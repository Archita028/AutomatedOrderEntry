package com.orderdesk.dto;

import java.util.List;

public class ExtractedConflict {
    private String productName;
    private List<Double> values;

    public String getProductName() { return productName; }
    public void setProductName(String productName) { this.productName = productName; }
    public List<Double> getValues() { return values; }
    public void setValues(List<Double> values) { this.values = values; }
}
