package com.example.settlement;

/** 주문 상품 한 줄. 금액은 부가세를 포함한 원 단위다. */
public record OrderLine(String sku, long unitPrice, int quantity) {

    public static final long MAX_UNIT_PRICE = 100_000_000;
    public static final int MAX_QUANTITY = 999;

    public OrderLine {
        Identifiers.check("상품 코드", sku);
        if (unitPrice < 0 || unitPrice > MAX_UNIT_PRICE) {
            throw new IllegalArgumentException("단가는 0~" + MAX_UNIT_PRICE + "원이어야 합니다");
        }
        if (quantity < 1 || quantity > MAX_QUANTITY) {
            throw new IllegalArgumentException("수량은 1~" + MAX_QUANTITY + "개여야 합니다");
        }
    }

    public long amount() {
        return unitPrice * quantity;
    }
}
