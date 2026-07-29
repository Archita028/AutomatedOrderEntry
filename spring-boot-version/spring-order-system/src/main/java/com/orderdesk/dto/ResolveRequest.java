package com.orderdesk.dto;

public class ResolveRequest {
    private String decision; // "confirm" or "reject"
    private String notes;

    public String getDecision() { return decision; }
    public void setDecision(String decision) { this.decision = decision; }
    public String getNotes() { return notes; }
    public void setNotes(String notes) { this.notes = notes; }
}
