import type { ExtractedField } from "@/lib/contract";

type ValueType = ExtractedField["value_type"];
export type Parsed = string | number | boolean;

/**
 * Kişinin yazdığı metinden sözleşmedeki değer. Anlamı belirsiz yazım tahmin edilmez, null döner.
 * Yalnızca noktalı üçlü grup (`1.234`) ekranda gösterildiği gibi bin ayracı sayılır.
 */
export function parseValue(text: string, type: ValueType): Parsed | null {
  const value = text.trim();
  switch (type) {
    case "string":
      return value === "" ? null : value;
    case "decimal":
      return decimal(value);
    case "integer": {
      const number = decimal(value);
      return number !== null && /^-?\d{1,15}$/.test(number) ? Number(number) : null;
    }
    case "date":
      return date(value);
    case "currency": {
      const code = value.toLocaleUpperCase("en-US");
      if (code === "TL" || code === "₺") return "TRY";
      return /^[A-Z]{3}$/.test(code) ? code : null;
    }
    case "boolean":
      return value === "Evet" ? true : value === "Hayır" ? false : null;
  }
}

function decimal(text: string): string | null {
  const compact = text.replace(/\s/g, "");
  const match =
    /^(-?)(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?$/.exec(compact) ?? /^(-?)(\d+)\.(\d+)$/.exec(compact);
  if (!match) return null;
  const [, sign = "", whole = "", fraction] = match;
  const digits = whole.replaceAll(".", "").replace(/^0+(?=\d)/, "");
  return sign + digits + (fraction === undefined ? "" : `.${fraction}`);
}

function date(text: string): string | null {
  const local = /^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$/.exec(text);
  const value = local
    ? `${local[3]}-${local[2]!.padStart(2, "0")}-${local[1]!.padStart(2, "0")}`
    : text;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().startsWith(value) ? value : null;
}
