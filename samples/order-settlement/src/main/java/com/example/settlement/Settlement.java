package com.example.settlement;

import java.math.BigInteger;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.stream.IntStream;

/**
 * 주문 한 건의 정산 결과. 모든 금액은 원 단위다.
 *
 * @param lineNets 할인을 상품별로 나눠 뺀 금액. 주문 상품과 순서가 같고, 합은 subtotal - discount다.
 */
public record Settlement(
        Order order, long subtotal, long discount, long shippingFee, List<Long> lineNets) {

    public static final long SHIPPING_FEE = 3_000;
    public static final long FREE_SHIPPING_FROM = 50_000;

    public static Settlement of(Order order) {
        long subtotal = order.lines().stream().mapToLong(OrderLine::amount).sum();
        long discount = order.coupon().map(coupon -> coupon.discountFor(subtotal)).orElse(0L);
        long shippingFee = subtotal - discount >= FREE_SHIPPING_FROM ? 0 : SHIPPING_FEE;
        return new Settlement(
                order, subtotal, discount, shippingFee, netAmounts(order, subtotal, discount));
    }

    /** 고객이 낼 금액. */
    public long total() {
        return subtotal - discount + shippingFee;
    }

    /** 낼 금액에 포함된 부가세. 1원 미만은 버린다. */
    public long vat() {
        return total() / 11;
    }

    public long supplyAmount() {
        return total() - vat();
    }

    /** 할인을 금액에 비례해 나누고, 남는 원은 버린 소수점 이하가 큰 상품부터 1원씩 더 할인한다. */
    private static List<Long> netAmounts(Order order, long subtotal, long discount) {
        List<OrderLine> lines = order.lines();
        if (discount == 0) {
            return lines.stream().map(OrderLine::amount).toList();
        }

        List<Long> nets = new ArrayList<>();
        long[] remainders = new long[lines.size()];
        long undistributed = discount;
        for (int i = 0; i < lines.size(); i++) {
            long amount = lines.get(i).amount();
            // 할인액과 금액의 곱은 long을 넘을 수 있다.
            BigInteger[] share =
                    BigInteger.valueOf(discount)
                            .multiply(BigInteger.valueOf(amount))
                            .divideAndRemainder(BigInteger.valueOf(subtotal));
            nets.add(amount - share[0].longValueExact());
            remainders[i] = share[1].longValueExact();
            undistributed -= share[0].longValueExact();
        }
        IntStream.range(0, lines.size())
                .boxed()
                .sorted(Comparator.comparingLong((Integer i) -> remainders[i]).reversed())
                .limit(undistributed)
                .forEach(i -> nets.set(i, nets.get(i) - 1));
        return List.copyOf(nets);
    }
}
