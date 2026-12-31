package com.example.settlement;

import java.io.IOException;
import java.io.PrintStream;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import java.util.List;

/** 주문 CSV를 읽어 정산 결과를 CSV로 출력한다. */
public final class Main {

    private Main() {}

    public static void main(String[] args) {
        System.exit(run(args, System.out, System.err));
    }

    /** 성공하면 0, 입력에 문제가 있으면 1, 사용법이 틀리면 2를 돌려준다. */
    static int run(String[] args, PrintStream out, PrintStream err) {
        if (args.length != 1) {
            err.println("사용법: order-settlement <주문.csv>");
            return 2;
        }
        List<String> rows;
        try {
            rows = Files.readAllLines(Path.of(args[0]));
        } catch (IOException | InvalidPathException error) {
            err.println("UTF-8 파일로 읽을 수 없습니다: " + args[0]);
            return 1;
        }

        OrderCsv.Result result = OrderCsv.parse(rows);
        if (!result.errors().isEmpty()) {
            result.errors().forEach(err::println);
            return 1;
        }
        out.println("order_id,subtotal,discount,shipping_fee,total,supply_amount,vat");
        for (Order order : result.orders()) {
            Settlement settlement = Settlement.of(order);
            out.printf(
                    "%s,%d,%d,%d,%d,%d,%d%n",
                    order.id(),
                    settlement.subtotal(),
                    settlement.discount(),
                    settlement.shippingFee(),
                    settlement.total(),
                    settlement.supplyAmount(),
                    settlement.vat());
        }
        return 0;
    }
}
