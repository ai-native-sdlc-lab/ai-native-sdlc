package com.example.settlement;

import java.util.HashMap;
import java.util.Map;

/**
 * 주문 한 건의 부분 환불을 계산한다. 할인받은 만큼을 뺀 실제 결제 금액만 돌려준다.
 *
 * <p>여러 번 나눠 환불해도 합계가 결제 금액과 정확히 같다. 배송비는 모두 환불할 때만 돌려준다.
 */
public final class RefundLedger {

    private final Settlement settlement;
    private final Map<String, Integer> refundedQuantities = new HashMap<>();
    private long refundedAmount;

    public RefundLedger(Settlement settlement) {
        this.settlement = settlement;
    }

    /** 환불을 기록하고 이번에 돌려줄 금액을 반환한다. */
    public long refund(String sku, int quantity) {
        int index = indexOf(sku);
        OrderLine line = settlement.order().lines().get(index);
        int before = refundedQuantities.getOrDefault(sku, 0);
        if (quantity < 1 || quantity > line.quantity() - before) {
            throw new IllegalArgumentException(
                    "환불할 수 있는 수량은 1~" + (line.quantity() - before) + "개입니다: " + sku);
        }

        int after = before + quantity;
        long net = settlement.lineNets().get(index);
        // 누적 금액의 차이로 계산해야 나눠서 환불해도 반올림 오차가 쌓이지 않는다.
        long amount = net * after / line.quantity() - net * before / line.quantity();

        refundedQuantities.put(sku, after);
        if (isFullyRefunded()) {
            amount += settlement.shippingFee();
        }
        refundedAmount += amount;
        return amount;
    }

    public long refundedAmount() {
        return refundedAmount;
    }

    private boolean isFullyRefunded() {
        return settlement.order().lines().stream()
                .allMatch(
                        line -> refundedQuantities.getOrDefault(line.sku(), 0) == line.quantity());
    }

    private int indexOf(String sku) {
        for (int i = 0; i < settlement.order().lines().size(); i++) {
            if (settlement.order().lines().get(i).sku().equals(sku)) {
                return i;
            }
        }
        throw new IllegalArgumentException("주문에 없는 상품입니다: " + sku);
    }
}
