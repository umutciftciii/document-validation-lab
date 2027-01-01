import { expect, test } from "vitest";

import example from "../../../../packages/contracts/examples/result.needs-review.json";
import type { ExtractionResult } from "./contract";
import { EMPTY, addRow, changeCount, enter, fieldAt, firstWrong, removeRow, toRequest } from "./draft";
import { parseValue } from "./parse";

test.each([
  ["decimal", "1.234,56", "1234.56"],
  ["decimal", "1234,5", "1234.5"],
  ["decimal", "1234.56", "1234.56"],
  ["decimal", "1.234", "1234"], // ekranda da böyle görünür
  ["decimal", "0,5", "0.5"],
  ["decimal", "007", "7"],
  ["decimal", "-12 000,00", "-12000.00"],
  ["decimal", "1,234.56", null],
  ["decimal", "12.34,5", null],
  ["decimal", "12 TL", null],
  ["decimal", "", null],
  ["integer", "1.200", 1200],
  ["integer", "1,5", null],
  ["date", "5.7.2026", "2026-07-05"],
  ["date", "2026-07-05", "2026-07-05"],
  ["date", "30.02.2026", null],
  ["date", "05.07.26", null],
  ["currency", "tl", "TRY"],
  ["currency", "eur", "EUR"],
  ["currency", "lira", null],
  ["string", "  Örnek A.Ş. ", "Örnek A.Ş."],
  ["string", " ", null],
  ["boolean", "Hayır", false],
] as const)("%s: %s", (type, text, expected) => {
  expect(parseValue(text, type)).toBe(expected);
});

const result = example as unknown as ExtractionResult;
const count = result.tables.line_items!.length;
const text = (value: string) => ({ text: value, missing: null });

test("eski değere dönen alan değişiklik sayılmaz", () => {
  const field = result.fields.supplier_name!;
  const changed = enter(EMPTY, "supplier_name", field, text("Başka"));
  expect(changeCount(changed)).toBe(1);
  expect(enter(changed, "supplier_name", field, text(String(field.value)))).toEqual(EMPTY);
});

test("yeni satırlar boşluksuz numaralanır, boş kalanı gönderilmez", () => {
  let draft = EMPTY;
  for (let i = 0; i < 4; i++) draft = addRow(draft, "line_items", count);
  const row = (i: number) => `line_items[${count + i}]`;
  expect(draft.added).toEqual([0, 1, 2, 3].map(row));
  draft = removeRow(draft, row(0));
  for (const i of [1, 3]) {
    const path = `${row(i)}.line_total`;
    draft = enter(draft, path, fieldAt(result, path), text(`${i},00`));
  }
  draft = removeRow(draft, "line_items[0]");
  expect(toRequest(draft, result)).toEqual({
    changes: [
      { path: `${row(0)}.line_total`, value: "1.00" },
      { path: `${row(1)}.line_total`, value: "3.00" },
    ],
    removed_rows: ["line_items[0]"],
  });
});

test("biçimi hatalı alan bulunur", () => {
  const field = result.fields.total!;
  expect(firstWrong(enter(EMPTY, "total", field, text("yüz")), result)).toBe("total");
  const missing = enter(EMPTY, "total", field, { text: "", missing: "illegible" });
  expect(firstWrong(missing, result)).toBeNull();
  expect(toRequest(missing, result)).toEqual({
    changes: [{ path: "total", value: null, missing_reason: "illegible" }],
  });
});
