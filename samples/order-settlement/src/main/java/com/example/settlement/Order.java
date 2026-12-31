package com.example.settlement;

import java.util.HashSet;
import java.util.List;
import java.util.Optional;
import java.util.Set;

/** 주문. 같은 상품은 한 줄로만 담을 수 있다. */
public record Order(String id, List<OrderLine> lines, Optional<Coupon> coupon) {

    public static final int MAX_LINES = 100;

    public Order {
        Identifiers.check("주문 번호", id);
        lines = List.copyOf(lines);
        if (lines.isEmpty() || lines.size() > MAX_LINES) {
            throw new IllegalArgumentException("주문 상품은 1~" + MAX_LINES + "줄이어야 합니다");
        }
        Set<String> skus = new HashSet<>();
        for (OrderLine line : lines) {
            if (!skus.add(line.sku())) {
                throw new IllegalArgumentException("같은 상품이 두 번 있습니다: " + line.sku());
            }
        }
    }
}
