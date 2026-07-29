package com.orderdesk.repository;

import com.orderdesk.model.Order;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface OrderRepository extends JpaRepository<Order, Long> {
    List<Order> findTop20ByCustomerNameOrderByIdDesc(String customerName);
    List<Order> findAllByOrderByIdDesc();
}
