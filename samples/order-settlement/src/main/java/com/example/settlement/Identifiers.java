package com.example.settlement;

import java.util.regex.Pattern;

final class Identifiers {

    private static final Pattern FORMAT = Pattern.compile("[A-Za-z0-9][A-Za-z0-9-]{0,39}");

    private Identifiers() {}

    static void check(String label, String value) {
        if (!FORMAT.matcher(value).matches()) {
            throw new IllegalArgumentException(
                    label + "는 영문, 숫자, -로 된 1~40자여야 합니다: " + value);
        }
    }
}
