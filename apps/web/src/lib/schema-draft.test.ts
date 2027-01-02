import { expect, test } from "vitest";

import { hasRepeatedNames, technicalName, toDefinition, type Entry } from "./schema-draft";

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
  const draft = (fields: string[], table: string, columns: string[]) =>
    toDefinition({
      title: "Form",
      fields: fields.map(entry),
      table: { label: table, columns: columns.map(entry) },
    });
  expect(hasRepeatedNames(draft(["Ad", "No"], "Kalemler", ["Ad"]))).toBe(false);
  expect(hasRepeatedNames(draft(["Ad", "ad"], "Kalemler", ["Ad"]))).toBe(true);
  expect(hasRepeatedNames(draft(["Kalemler"], "Kalemler", ["Ad"]))).toBe(true);
  expect(hasRepeatedNames(draft(["Ad"], "Kalemler", ["Tutar", "tutar."]))).toBe(true);
});
