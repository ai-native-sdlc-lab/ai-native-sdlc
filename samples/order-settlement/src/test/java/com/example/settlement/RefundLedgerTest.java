package com.example.settlement;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Test;

class RefundLedgerTest {

    /** 상품 금액 11,000원에서 1,000원을 할인하고 배송비 3,000원을 더한 주문. */
    private final Settlement settlement =
            Settlement.of(
                    new Order(
                            "A-1",
                            List.of(new OrderLine("S1", 3_000, 3), new OrderLine("S2", 2_000, 1)),
                            Optional.of(new Coupon.Fixed(1_000, 0))));

    private final RefundLedger ledger = new RefundLedger(settlement);

    @Test
    void refundExcludesDiscountedAmount() {
        assertEquals(List.of(8_182L, 1_818L), settlement.lineNets());
        assertEquals(1_818, ledger.refund("S2", 1));
    }

    @Test
    void separateRefundsAddUpToTotal() {
        assertEquals(2_727, ledger.refund("S1", 1));
        assertEquals(2_727, ledger.refund("S1", 1));
        assertEquals(1_818, ledger.refund("S2", 1));
        assertEquals(2_728 + 3_000, ledger.refund("S1", 1));
        assertEquals(settlement.total(), ledger.refundedAmount());
    }

    @Test
    void cannotRefundMoreThanOrdered() {
        ledger.refund("S1", 2);

        assertThrows(IllegalArgumentException.class, () -> ledger.refund("S1", 2));
        assertThrows(IllegalArgumentException.class, () -> ledger.refund("S1", 0));
        assertThrows(IllegalArgumentException.class, () -> ledger.refund("S9", 1));
        assertEquals(5_454, ledger.refundedAmount());
    }
}
