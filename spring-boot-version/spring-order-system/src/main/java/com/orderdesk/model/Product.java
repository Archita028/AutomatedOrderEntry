package com.orderdesk.model;

import jakarta.persistence.*;

@Entity
@Table(name = "products")
public class Product {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(unique = true, nullable = false)
    private String sku;

    @Column(nullable = false)
    private String name;

    @Column(nullable = false)
    private Double unitPrice;

    @Column(nullable = false)
    private Integer maxOrderQty;

    public Product() {}

    public Product(String sku, String name, Double unitPrice, Integer maxOrderQty) {
        this.sku = sku;
        this.name = name;
        this.unitPrice = unitPrice;
        this.maxOrderQty = maxOrderQty;
    }

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }
    public String getSku() { return sku; }
    public void setSku(String sku) { this.sku = sku; }
    public String getName() { return name; }
    public void setName(String name) { this.name = name; }
    public Double getUnitPrice() { return unitPrice; }
    public void setUnitPrice(Double unitPrice) { this.unitPrice = unitPrice; }
    public Integer getMaxOrderQty() { return maxOrderQty; }
    public void setMaxOrderQty(Integer maxOrderQty) { this.maxOrderQty = maxOrderQty; }
}
