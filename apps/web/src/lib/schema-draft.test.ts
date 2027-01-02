import { expect, test } from "vitest";

import { hasRepeatedNames, isEditable, technicalName, toDefinition, toDraft, type Entry } from "./schema-draft";

const entry = (label: string): Entry => ({ key: 1, label, kind: "string", required: false });

test("görünen addan şema adı çıkar", () => {
  expect(technicalName(" Müşteri T.C. no ")).toBe("musteri_t_c_no");
  expect(technicalName("IBAN")).toBe("iban");
  expect(technicalName("İŞLEM ŞUBESİ")).toBe("islem_subesi");
  expect(technicalName("2. kefil")).toBe("alan_2_kefil");
  expect(technicalName("???")).toBe("alan");
  expect(technicalName("a".repeat(80))).toHaveLength(64);
});

test("yinelenen adlar bulunur", () => {
  const draft = (fields: string[], table: string, columns: string[]) => ({
    title: "Form",
    fields: fields.map(entry),
    table: { label: table, columns: columns.map(entry) },
  });
  expect(hasRepeatedNames(draft(["Ad", "No"], "Kalemler", ["Ad"]))).toBe(false);
  expect(hasRepeatedNames(draft(["Ad", "ad"], "Kalemler", ["Ad"]))).toBe(true);
  expect(hasRepeatedNames(draft(["Kalemler"], "Kalemler", ["Ad"]))).toBe(true);
  expect(hasRepeatedNames(draft(["Ad"], "Kalemler", ["Tutar", "tutar."]))).toBe(true);
});

test("düzenlenen türde alanlar şema adını korur", () => {
  const base = toDefinition({
    title: "Form",
    fields: [entry("Tutar"), entry("Ad")],
    table: { label: "Kalemler", columns: [entry("Miktar")] },
  });
  expect(isEditable(base)).toBe(true);
  expect(isEditable({ ...base, rules: ["line_items_total"] })).toBe(false);
  const draft = toDraft("Form", base);
  expect(toDefinition(draft, base)).toEqual(base);

  const [amount, name] = draft.fields;
  const changed = { ...draft, title: "Yeni ad", fields: [{ ...amount!, label: "Peşinat" }, name!, entry("Tutar")] };
  expect(hasRepeatedNames(changed)).toBe(false);
  const next = toDefinition(changed, base);
  expect([next.name, next.document_type, next.description]).toEqual(["form", "form", "Yeni ad"]);
  expect(next.fields.map((field) => [field.name, field.description])).toEqual([
    ["tutar", "Peşinat"],
    ["ad", "Ad"],
    ["tutar_2", "Tutar"],
  ]);
});
