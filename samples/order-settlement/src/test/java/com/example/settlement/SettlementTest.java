package com.example.settlement;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

class SettlementTest {

    private static Settlement settle(Coupon coupon, OrderLine... lines) {
        return Settlement.of(new Order("A-1", List.of(lines), Optional.ofNullable(coupon)));
    }

    private static OrderLine line(String sku, long unitPrice, int quantity) {
        return new OrderLine(sku, unitPrice, quantity);
    }

    @ParameterizedTest
    @CsvSource({"49999, 3000", "50000, 0", "0, 3000"})
    void shippingIsFreeFromFiftyThousandWon(long price, long expectedFee) {
        assertEquals(expectedFee, settle(null, line("S1", price, 1)).shippingFee());
    }

    @Test
    void shippingIsDecidedAfterDiscount() {
        Settlement settlement = settle(new Coupon.Fixed(1, 0), line("S1", 50_000, 1));

        assertEquals(3_000, settlement.shippingFee());
        assertEquals(52_999, settlement.total());
    }

    @Test
    void vatIsRoundedDownAndAddsUpToTotal() {
        Settlement settlement = settle(null, line("S1", 50_005, 1));

        assertEquals(4_545, settlement.vat());
        assertEquals(45_460, settlement.supplyAmount());
    }

    @ParameterizedTest
    @CsvSource({"9999, 0", "10000, 5000", "20000, 5000"})
    void fixedCouponNeedsMinimumOrder(long price, long expected) {
        Coupon coupon = new Coupon.Fixed(5_000, 10_000);
        assertEquals(expected, settle(coupon, line("S1", price, 1)).discount());
    }

    @Test
    void discountNeverExceedsSubtotal() {
        Settlement settlement = settle(new Coupon.Fixed(5_000, 0), line("S1", 3_000, 1));

        assertEquals(3_000, settlement.discount());
        assertEquals(3_000, settlement.total());
    }

    @ParameterizedTest
    @CsvSource({"9999, 0", "10009, 1000", "30000, 3000", "30010, 3000"})
    void percentCouponIsRoundedDownAndCapped(long price, long expected) {
        Coupon coupon = new Coupon.Percent(10, 10_000, 3_000);
        assertEquals(expected, settle(coupon, line("S1", price, 1)).discount());
    }

    @Test
    void discountIsSplitWithoutLosingWon() {
        Settlement settlement =
                settle(
                        new Coupon.Fixed(1_000, 0),
                        line("S1", 1_000, 1),
                        line("S2", 1_000, 1),
                        line("S3", 1_000, 1));

        assertEquals(List.of(666L, 667L, 667L), settlement.lineNets());
    }

    @Test
    void largestAmountsDoNotOverflow() {
        OrderLine[] lines = new OrderLine[Order.MAX_LINES];
        for (int i = 0; i < lines.length; i++) {
            lines[i] = line("S" + i, OrderLine.MAX_UNIT_PRICE, OrderLine.MAX_QUANTITY);
        }
        Settlement settlement = settle(new Coupon.Percent(99, 0, Long.MAX_VALUE), lines);

        assertEquals(9_990_000_000_000L, settlement.subtotal());
        assertEquals(99_900_000_000L, settlement.total());
        assertEquals(
                settlement.total(), settlement.lineNets().stream().mapToLong(Long::longValue).sum());
    }

    @Test
    void invalidValuesAreRejected() {
        assertThrows(IllegalArgumentException.class, () -> line("S1", -1, 1));
        assertThrows(IllegalArgumentException.class, () -> line("S1", 100_000_001, 1));
        assertThrows(IllegalArgumentException.class, () -> line("S1", 1, 0));
        assertThrows(IllegalArgumentException.class, () -> line("S1", 1, 1_000));
        assertThrows(IllegalArgumentException.class, () -> line("=1+1", 1, 1));
        assertThrows(IllegalArgumentException.class, () -> new Coupon.Percent(0, 0, 1));
        assertThrows(IllegalArgumentException.class, () -> new Coupon.Percent(101, 0, 1));
        assertThrows(IllegalArgumentException.class, () -> new Coupon.Fixed(0, 0));
        assertThrows(IllegalArgumentException.class, () -> settle(null));
        assertThrows(
                IllegalArgumentException.class,
                () -> settle(null, line("S1", 1, 1), line("S1", 1, 1)));
    }
}
