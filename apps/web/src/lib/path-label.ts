import { fieldLabel } from "@/messages/schema-labels";

/** `line_items[0].quantity` → "Miktar, 1. satır" */
export function pathLabel(schema: string, path: string): string {
  const match = /^(\w+)\[(\d+)\]\.(\w+)$/.exec(path);
  if (!match) return fieldLabel(schema, path);
  const [, table = "", row = "0", column = ""] = match;
  return `${fieldLabel(schema, column, table)}, ${Number(row) + 1}. satır`;
}
