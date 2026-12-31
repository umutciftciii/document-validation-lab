import { expect, test } from "vitest";

import { pathLabel } from "@/lib/path-label";

import invoice from "../../../../packages/contracts/schemas/invoice.v1.json";
import { fieldLabel } from "./schema-labels";

test("fatura şemasındaki her alanın Türkçe adı var", () => {
  const names = [
    ...invoice.fields.map(({ name }) => [name, undefined] as const),
    ...invoice.tables.map(({ name }) => [name, undefined] as const),
    ...invoice.tables.flatMap((table) => table.columns.map(({ name }) => [name, table.name] as const)),
  ];
  // Adı olmayan alan, bilinmeyen şemadaki gibi İngilizce adından okunur.
  const missing = names.filter(([name, table]) => fieldLabel("invoice", name, table) === fieldLabel("?", name, table));
  expect(missing).toEqual([]);
});

test("bilinmeyen şema da okunur", () => {
  expect(fieldLabel("waybill", "shipped_at")).toBe("Shipped at");
  expect(pathLabel("invoice", "line_items[2].quantity")).toBe("Miktar, 3. satır");
});
