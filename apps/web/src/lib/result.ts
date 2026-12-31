import type { ExtractedField, ExtractionResult } from "@/lib/contract";

export interface Cell {
  path: string;
  field: ExtractedField;
}

/** Belgenin bütün alanları; yol biçimi sözleşmedeki `FieldPath` ile aynıdır. */
export function cells(result: ExtractionResult): Cell[] {
  const found = Object.entries(result.fields).map(([path, field]) => ({ path, field }));
  for (const [table, rows] of Object.entries(result.tables)) {
    rows.forEach((row, index) => {
      for (const [name, field] of Object.entries(row)) {
        found.push({ path: `${table}[${index}].${name}`, field });
      }
    });
  }
  return found;
}
