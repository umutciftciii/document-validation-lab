import { expect, test } from "vitest";

import { fieldValue } from "./format";

test.each([
  ["decimal", "1234567.80", "1.234.567,80"],
  ["decimal", "-1200", "-1.200"],
  ["decimal", "0.5", "0,5"],
  // Sayıya çevrilseydi basamak kaybederdi.
  ["decimal", "12345678901234567890.123456789", "12.345.678.901.234.567.890,123456789"],
  // Biçimi geçersiz değer olduğu gibi görünür, gizlenmez.
  ["decimal", "1.200,00", "1.200,00"],
  ["integer", 1200, "1.200"],
  ["date", "2026-02-18", "18.02.2026"],
  ["date", "18.2.26", "18.2.26"],
  ["string", "007", "007"],
  ["boolean", false, "Hayır"],
  ["string", null, null],
] as const)("%s %s", (value_type, value, expected) => {
  expect(fieldValue({ value, value_type })).toBe(expected);
});
