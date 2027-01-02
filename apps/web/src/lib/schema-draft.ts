import type { DocumentSchemaDefinition } from "./contract";

export type Kind = "string" | "decimal" | "date" | "currency";

export interface Entry {
  key: number;
  label: string;
  kind: Kind;
  required: boolean;
}

export interface SchemaDraft {
  title: string;
  fields: Entry[];
  table: { label: string; columns: Entry[] } | null;
}

const LETTERS: Record<string, string> = { ı: "i", ğ: "g", ü: "u", ş: "s", ö: "o", ç: "c", â: "a", î: "i", û: "u" };
const LONGEST = 64;

/** Görünen addan şema adı: "Müşteri T.C. no" → "musteri_t_c_no". */
export function technicalName(label: string): string {
  const plain = [...label.trim().toLocaleLowerCase("tr-TR")]
    .map((letter) => LETTERS[letter] ?? letter)
    .join("")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+/, "");
  const started = /^[a-z]/.test(plain) ? plain : `alan_${plain}`;
  return started.slice(0, LONGEST).replace(/_+$/, "");
}

const definitionOf = ({ label, kind, required }: Entry) => ({
  name: technicalName(label),
  type: kind,
  required,
  description: label.trim(),
});

export function toDefinition({ title, fields, table }: SchemaDraft): DocumentSchemaDefinition {
  const name = technicalName(title);
  return {
    name,
    version: 1,
    document_type: name,
    description: title.trim(),
    fields: fields.map(definitionOf),
    tables:
      table === null
        ? []
        : [
            {
              name: technicalName(table.label),
              description: table.label.trim(),
              required: false,
              columns: table.columns.map(definitionOf),
            },
          ],
    rules: [],
  };
}

/** Ayrı yazılmış iki ad aynı şema adına dönebilir: "Tel. no" ve "Tel no". */
export function hasRepeatedNames({ fields, tables }: DocumentSchemaDefinition): boolean {
  const groups = [
    [...fields.map(({ name }) => name), ...tables.map(({ name }) => name)],
    ...tables.map(({ columns }) => columns.map(({ name }) => name)),
  ];
  return groups.some((names) => new Set(names).size !== names.length);
}
