package com.example.settlement;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/** 주문 CSV를 읽는다. 한 줄이 주문 상품 하나이고, 주문 번호가 같은 줄을 한 주문으로 묶는다. */
public final class OrderCsv {

    public static final String HEADER = "order_id,sku,unit_price,quantity,coupon";

    /** 오류가 하나라도 있으면 주문을 돌려주지 않는다. */
    public record Result(List<Order> orders, List<String> errors) {}

    private record Draft(int firstLine, String coupon, List<OrderLine> lines) {}

    private OrderCsv() {}

    public static Result parse(List<String> rows) {
        if (rows.isEmpty() || !withoutByteOrderMark(rows.getFirst()).equals(HEADER)) {
            return new Result(List.of(), List.of("1행: 첫 줄은 " + HEADER + " 이어야 합니다"));
        }

        List<String> errors = new ArrayList<>();
        Map<String, Draft> drafts = new LinkedHashMap<>();
        for (int i = 1; i < rows.size(); i++) {
            if (rows.get(i).isBlank()) {
                continue;
            }
            try {
                addRow(drafts, rows.get(i), i + 1);
            } catch (IllegalArgumentException error) {
                errors.add((i + 1) + "행: " + error.getMessage());
            }
        }

        List<Order> orders = new ArrayList<>();
        drafts.forEach(
                (id, draft) -> {
                    try {
                        orders.add(new Order(id, draft.lines(), parseCoupon(draft.coupon())));
                    } catch (IllegalArgumentException error) {
                        errors.add(draft.firstLine() + "행 주문 " + id + ": " + error.getMessage());
                    }
                });
        if (orders.isEmpty() && errors.isEmpty()) {
            errors.add("주문이 없습니다");
        }
        return new Result(errors.isEmpty() ? List.copyOf(orders) : List.of(), List.copyOf(errors));
    }

    private static void addRow(Map<String, Draft> drafts, String row, int lineNumber) {
        if (row.contains("\"")) {
            throw new IllegalArgumentException("따옴표는 지원하지 않습니다");
        }
        String[] cells = row.split(",", -1);
        if (cells.length != 5) {
            throw new IllegalArgumentException("열이 5개여야 하는데 " + cells.length + "개입니다");
        }
        String orderId = cells[0].strip();
        String coupon = cells[4].strip();
        OrderLine line =
                new OrderLine(
                        cells[1].strip(),
                        parseNumber("단가", cells[2]),
                        Math.toIntExact(
                                Math.min(parseNumber("수량", cells[3]), Integer.MAX_VALUE)));

        Draft draft =
                drafts.computeIfAbsent(
                        orderId, id -> new Draft(lineNumber, coupon, new ArrayList<>()));
        if (!draft.coupon().equals(coupon)) {
            throw new IllegalArgumentException("한 주문의 쿠폰은 모두 같아야 합니다: " + orderId);
        }
        draft.lines().add(line);
    }

    /** FIXED:할인액:최소주문 또는 PERCENT:할인율:최소주문:최대할인. 비어 있으면 쿠폰이 없다. */
    private static Optional<Coupon> parseCoupon(String text) {
        if (text.isEmpty()) {
            return Optional.empty();
        }
        String[] parts = text.split(":", -1);
        if (parts[0].equals("FIXED") && parts.length == 3) {
            return Optional.of(
                    new Coupon.Fixed(
                            parseNumber("할인액", parts[1]), parseNumber("최소 주문", parts[2])));
        }
        if (parts[0].equals("PERCENT") && parts.length == 4) {
            return Optional.of(
                    new Coupon.Percent(
                            (int) Math.min(parseNumber("할인율", parts[1]), Integer.MAX_VALUE),
                            parseNumber("최소 주문", parts[2]),
                            parseNumber("최대 할인", parts[3])));
        }
        throw new IllegalArgumentException("쿠폰 형식이 올바르지 않습니다: " + text);
    }

    private static long parseNumber(String label, String text) {
        String digits = text.strip();
        if (!digits.matches("[0-9]{1,15}")) {
            throw new IllegalArgumentException(label + "은(는) 0 이상의 정수여야 합니다: " + digits);
        }
        return Long.parseLong(digits);
    }

    /** 엑셀에서 저장한 UTF-8 CSV는 맨 앞에 BOM이 붙는다. */
    private static String withoutByteOrderMark(String text) {
        return text.startsWith("\uFEFF") ? text.substring(1) : text;
    }
}
