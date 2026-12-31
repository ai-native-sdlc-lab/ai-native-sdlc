package com.example.settlement;

/** 상품 금액에 적용하는 할인. */
public sealed interface Coupon {

    /** 상품 금액이 최소 주문 금액보다 적으면 0이고, 상품 금액을 넘지 않는다. */
    long discountFor(long subtotal);

    /** 정액 할인. */
    record Fixed(long amount, long minimumOrder) implements Coupon {
        public Fixed {
            requirePositive("할인 금액", amount);
            requireNotNegative("최소 주문 금액", minimumOrder);
        }

        @Override
        public long discountFor(long subtotal) {
            return subtotal < minimumOrder ? 0 : Math.min(amount, subtotal);
        }
    }

    /** 정률 할인. 1원 미만은 버린다. */
    record Percent(int rate, long minimumOrder, long maximumDiscount) implements Coupon {
        public Percent {
            if (rate < 1 || rate > 100) {
                throw new IllegalArgumentException("할인율은 1~100%여야 합니다");
            }
            requireNotNegative("최소 주문 금액", minimumOrder);
            requirePositive("최대 할인 금액", maximumDiscount);
        }

        @Override
        public long discountFor(long subtotal) {
            return subtotal < minimumOrder ? 0 : Math.min(subtotal * rate / 100, maximumDiscount);
        }
    }

    private static void requirePositive(String label, long value) {
        if (value < 1) {
            throw new IllegalArgumentException(label + "은 1원 이상이어야 합니다");
        }
    }

    private static void requireNotNegative(String label, long value) {
        if (value < 0) {
            throw new IllegalArgumentException(label + "은 0원 이상이어야 합니다");
        }
    }
}
