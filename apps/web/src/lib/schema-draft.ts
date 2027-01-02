import type { DocumentSchemaDefinition } from "./contract";

export type Kind = "string" | "decimal" | "date" | "currency";

export interface Entry {
  key: number;
  /** Kayıtlı alanın şema adı. Görünen ad değişse de kalır; örnekler ve eski sonuçlar ona bağlıdır. */
  name?: string;
  label: string;
  kind: Kind;
  required: boolean;
}

export interface SchemaDraft {
  title: string;
  fields: Entry[];
  table: { name?: string; label: string; columns: Entry[] } | null;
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

/** Yeni alan, adı değiştirilmiş eski bir alanın şema adını alamaz: "tutar" doluysa "tutar_2". */
function namer(items: { name?: string }[]) {
  const used = new Set(items.flatMap(({ name }) => name ?? []));
  return ({ name, label }: { name?: string; label: string }): string => {
    if (name !== undefined) return name;
    const plain = technicalName(label);
    let free = plain;
    for (let n = 2; used.has(free); n++) free = `${plain.slice(0, LONGEST - 4)}_${n}`;
    used.add(free);
    return free;
  };
}

const definitionsOf = (entries: Entry[], nameOf: ReturnType<typeof namer>) =>
  entries.map((entry) => ({
    name: nameOf(entry),
    type: entry.kind,
    required: entry.required,
    description: entry.label.trim(),
  }));

/** `base` düzenlenen türün yayındaki sürümüdür; sürüm numarasını kaydeden verir. */
export function toDefinition(
  { title, fields, table }: SchemaDraft,
  base?: DocumentSchemaDefinition,
): DocumentSchemaDefinition {
  const name = base?.name ?? technicalName(title);
  const nameOf = namer([...fields, ...(table === null ? [] : [table])]);
  return {
    name,
    version: base?.version ?? 1,
    document_type: base?.document_type ?? name,
    description: title.trim(),
    fields: definitionsOf(fields, nameOf),
    tables:
      table === null
        ? []
        : [
            {
              name: nameOf(table),
              description: table.label.trim(),
              required: base?.tables[0]?.required ?? false,
              columns: definitionsOf(table.columns, namer(table.columns)),
            },
          ],
    rules: [],
  };
}

const KINDS: ReadonlySet<string> = new Set<Kind>(["string", "decimal", "date", "currency"]);

/** Form yalnızca kendi açabildiği türü düzenler; kurallı veya çok tablolu tür API ile değişir. */
export function isEditable({ fields, tables, rules }: DocumentSchemaDefinition): boolean {
  const all = [...fields, ...tables.flatMap(({ columns }) => columns)];
  return (
    rules.length === 0 &&
    tables.length <= 1 &&
    all.every(({ type, critical }) => KINDS.has(type) && !critical)
  );
}

export function toDraft(title: string, { fields, tables }: DocumentSchemaDefinition): SchemaDraft {
  let key = 0;
  const entries = (items: DocumentSchemaDefinition["fields"]): Entry[] =>
    items.map(({ name, type, required, description }) => ({
      key: --key,
      name,
      label: description || name,
      kind: type as Kind,
      required,
    }));
  const [table] = tables;
  return {
    title,
    fields: entries(fields),
    table:
      table === undefined
        ? null
        : { name: table.name, label: table.description || table.name, columns: entries(table.columns) },
  };
}

/** Ayrı yazılmış iki ad aynı sayılabilir: "Tel. no" ve "Tel no". */
export function hasRepeatedNames({ fields, table }: SchemaDraft): boolean {
  const groups = [[...fields, ...(table === null ? [] : [table])], table?.columns ?? []];
  return groups.some(
    (items) => new Set(items.map(({ label }) => technicalName(label))).size !== items.length,
  );
}
