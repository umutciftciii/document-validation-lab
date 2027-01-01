import type { ExtractedField, ExtractionResult, MissingReason, ReviewRequest } from "@/lib/contract";
import { fieldValue } from "@/lib/format";
import { parseValue } from "@/lib/parse";

/** Alanın henüz kaydedilmemiş hali: yazılan metin veya değerin neden olmadığı. */
export interface Entry {
  text: string;
  missing: MissingReason | null;
}

/** Satır numaraları sonuçtakilerdir; eklenen satırlar onlardan sonra gelir, silineni atlanır. */
export interface Draft {
  entries: Record<string, Entry>;
  removed: string[];
  added: string[];
}

export const EMPTY: Draft = { entries: {}, removed: [], added: [] };

export const rowOf = (path: string): string | null => /^(\w+\[\d+\])\./.exec(path)?.[1] ?? null;
const split = (row: string): [string, number] => {
  const [table = "", index = "0"] = row.slice(0, -1).split("[");
  return [table, Number(index)];
};

export function entryOf(field: ExtractedField): Entry {
  return { text: fieldValue(field) ?? "", missing: field.missing_reason };
}

/** Eski haline dönen alan değişiklik sayılmaz. */
export function enter(draft: Draft, path: string, field: ExtractedField, entry: Entry): Draft {
  const entries = { ...draft.entries };
  const before = entryOf(field);
  const same =
    before.missing === entry.missing && (entry.missing !== null || before.text === entry.text);
  if (same) delete entries[path];
  else entries[path] = entry;
  return { ...draft, entries };
}

export function addRow(draft: Draft, table: string, count: number): Draft {
  const used = draft.added.map(split).flatMap(([name, index]) => (name === table ? [index] : []));
  return { ...draft, added: [...draft.added, `${table}[${Math.max(count - 1, ...used) + 1}]`] };
}

export function removeRow(draft: Draft, row: string): Draft {
  const entries = Object.fromEntries(
    Object.entries(draft.entries).filter(([path]) => rowOf(path) !== row),
  );
  return draft.added.includes(row)
    ? { ...draft, entries, added: draft.added.filter((name) => name !== row) }
    : { ...draft, entries, removed: [...draft.removed, row] };
}

export function restoreRow(draft: Draft, row: string): Draft {
  return { ...draft, removed: draft.removed.filter((name) => name !== row) };
}

/** Yoldaki alan; eklenen satırda boş hücre. Tür şemadan gelir. */
export function fieldAt(result: ExtractionResult, path: string): ExtractedField {
  const [, table = "", row = "", column = ""] = /^(\w+)\[(\d+)\]\.(\w+)$/.exec(path) ?? [];
  const field = table === "" ? result.fields[path] : result.tables[table]?.[Number(row)]?.[column];
  return (
    field ?? {
      value: null,
      value_type:
        result.schema.columns[table]?.find(({ name }) => name === column)?.value_type ?? "string",
      raw_value: null,
      missing_reason: "not_found",
      confidence: null,
      evidence: null,
      validation: { passed: true, codes: [] },
    }
  );
}

export function changeCount({ entries, removed }: Draft): number {
  return Object.keys(entries).length + removed.length;
}

/** Biçimi hatalı ilk alan; yoksa null. */
export function firstWrong(draft: Draft, result: ExtractionResult): string | null {
  const wrong = Object.entries(draft.entries).find(
    ([path, { text, missing }]) =>
      missing === null && parseValue(text, fieldAt(result, path).value_type) === null,
  );
  return wrong?.[0] ?? null;
}

/** Sunucuya giden düzeltme. Hiçbir hücresi doldurulmamış yeni satır gönderilmez. */
export function toRequest(
  draft: Draft,
  result: ExtractionResult,
): Pick<ReviewRequest, "changes" | "removed_rows"> {
  const next: Record<string, number> = {};
  const renamed: Record<string, string> = {};
  for (const row of draft.added) {
    if (!Object.keys(draft.entries).some((path) => rowOf(path) === row)) continue;
    const [table] = split(row);
    const index = next[table] ?? result.tables[table]?.length ?? 0;
    renamed[row] = `${table}[${index}]`;
    next[table] = index + 1;
  }
  const changes = Object.entries(draft.entries).map(([path, { text, missing }]) => {
    const row = rowOf(path);
    const target = row === null ? path : (renamed[row] ?? row) + path.slice(row.length);
    return missing === null
      ? { path: target, value: parseValue(text, fieldAt(result, path).value_type) }
      : { path: target, value: null, missing_reason: missing };
  });
  return {
    ...(changes.length > 0 && { changes }),
    ...(draft.removed.length > 0 && { removed_rows: draft.removed }),
  };
}
