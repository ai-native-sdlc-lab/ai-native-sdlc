package com.example.settlement;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class MainTest {

    @TempDir Path directory;

    private final ByteArrayOutputStream out = new ByteArrayOutputStream();
    private final ByteArrayOutputStream err = new ByteArrayOutputStream();

    private int run(String... args) {
        return Main.run(
                args,
                new PrintStream(out, true, StandardCharsets.UTF_8),
                new PrintStream(err, true, StandardCharsets.UTF_8));
    }

    private int runWithRows(String... rows) throws IOException {
        Path file = directory.resolve("orders.csv");
        Files.writeString(file, OrderCsv.HEADER + "\n" + String.join("\n", rows));
        return run(file.toString());
    }

    private String errors() {
        return err.toString(StandardCharsets.UTF_8);
    }

    @Test
    void printsSettlementPerOrder() throws IOException {
        int exitCode =
                runWithRows(
                        "A-1,S1,10000,2,PERCENT:10:0:5000",
                        "A-2,S1,60000,1,",
                        "A-1,S2,5000,1,PERCENT:10:0:5000");

        assertEquals(0, exitCode, errors());
        assertEquals(
                """
                order_id,subtotal,discount,shipping_fee,total,supply_amount,vat
                A-1,25000,2500,3000,25500,23182,2318
                A-2,60000,0,0,60000,54546,5454
                """,
                out.toString(StandardCharsets.UTF_8));
    }

    @Test
    void acceptsByteOrderMark() throws IOException {
        Path file = directory.resolve("excel.csv");
        Files.writeString(file, "\uFEFF" + OrderCsv.HEADER + "\r\nA-1,S1,1000,1,\r\n");

        assertEquals(0, run(file.toString()), errors());
    }

    @Test
    void reportsEveryBadRowAndPrintsNoResult() throws IOException {
        int exitCode =
                runWithRows(
                        "A-1,S1,1000,1,",
                        "A-2,S1,천원,1,",
                        "A-3,S1,1000,0,",
                        "A-4,S1,1000",
                        "A-5,S1,1000,1,HALF",
                        "A-1,S2,1000,1,FIXED:100:0",
                        "A-6,\"S1\",1000,1,");

        assertEquals(1, exitCode);
        assertEquals("", out.toString(StandardCharsets.UTF_8));
        assertEquals(6, errors().lines().count(), errors());
        for (int line = 3; line <= 8; line++) {
            assertTrue(errors().contains(line + "행"), errors());
        }
    }

    @Test
    void rejectsEmptyInputAndBadUsage() throws IOException {
        assertEquals(1, runWithRows());
        assertEquals(1, run(directory.resolve("missing.csv").toString()));
        assertEquals(2, run());
    }
}
