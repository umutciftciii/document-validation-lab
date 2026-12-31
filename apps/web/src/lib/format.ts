import type { ExtractedField } from "@/lib/contract";
import { tr } from "@/messages/tr";

/** Ondalık değer metin olarak biçimlenir: sayıya çevirmek basamak kaybettirebilir. */
function decimal(value: string): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) return value;
  const [, sign = "", whole = "", fraction] = match;
  const grouped = whole.replace(/\B(?=(\d{3})+$)/g, ".");
  return sign + grouped + (fraction === undefined ? "" : `,${fraction}`);
}

function date(value: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  return match ? `${match[3]}.${match[2]}.${match[1]}` : value;
}

export function fieldValue({ value, value_type }: Pick<ExtractedField, "value" | "value_type">): string | null {
  if (value === null) return null;
  if (typeof value === "boolean") return value ? "Evet" : "Hayır";
  if (value_type === "decimal" || value_type === "integer") return decimal(String(value));
  return value_type === "date" ? date(String(value)) : String(value);
}

const timestampFormat = new Intl.DateTimeFormat(tr.locale, { dateStyle: "medium", timeStyle: "short" });

export function timestamp(value: string): string {
  return timestampFormat.format(new Date(value));
}
