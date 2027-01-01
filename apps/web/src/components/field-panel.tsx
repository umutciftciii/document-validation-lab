"use client";

import { useEffect, useRef, type ReactNode } from "react";

import type { ExtractedField, ExtractionResult } from "@/lib/contract";
import {
  addRow,
  enter,
  fieldAt,
  removeRow,
  restoreRow,
  rowOf,
  type Draft,
  type Entry,
} from "@/lib/draft";
import { fieldValue } from "@/lib/format";
import { parseValue } from "@/lib/parse";
import { pathLabel } from "@/lib/path-label";
import { fieldLabel } from "@/messages/schema-labels";
import { tr } from "@/messages/tr";

import { FieldEditor } from "./field-editor";

interface PanelProps {
  result: ExtractionResult;
  selected: string | null;
  onSelect: (path: string | null) => void;
  draft: Draft;
  /** Yoksa belge salt okunurdur. */
  onDraft: ((draft: Draft) => void) | null;
  children?: ReactNode;
}

export function FieldPanel(props: PanelProps) {
  const { result, selected, onSelect, draft, onDraft, children } = props;
  const panel = useRef<HTMLElement>(null);
  const schema = result.schema.name;
  const fields = Object.entries(result.fields);

  useEffect(() => {
    for (const target of [".editor", "[aria-pressed=true]"]) {
      panel.current?.querySelector(target)?.scrollIntoView?.({ block: "nearest" });
    }
  }, [selected]);

  return (
    <section className="panel" aria-label={tr.document.fields} ref={panel}>
      <div className="reasons">
        <h2>{tr.document.reasons}</h2>
        <ul>
          {result.reasons.map((code) => (
            <li key={code} className={code}>
              {tr.reason[code]}
            </li>
          ))}
        </ul>
      </div>
      <h2>{tr.document.fields}</h2>
      {fields.length === 0 && <p>{tr.document.noFields}</p>}
      <ul className="fields">
        {fields.map(([name, field]) => {
          const entry = draft.entries[name];
          return (
            <li key={name}>
              <button
                type="button"
                data-path={name}
                aria-pressed={selected === name}
                onClick={() => onSelect(name)}
                className={style(field, entry)}
              >
                <span className="label">{fieldLabel(schema, name)}</span>
                <Value field={field} entry={entry} />
                <Notes field={field} entry={entry} />
              </button>
              {selected === name && <Editor {...props} path={name} />}
            </li>
          );
        })}
      </ul>
      {Object.keys(result.tables).map((table) => (
        <Table key={table} {...{ result, table, selected, onSelect, draft, onDraft }} />
      ))}
      {children}
    </section>
  );
}

function style(field: ExtractedField, entry: Entry | undefined): string | undefined {
  if (entry !== undefined) return "edited";
  return field.validation.passed ? undefined : "problem";
}

function Editor({ result, draft, onDraft, path }: PanelProps & { path: string }) {
  if (onDraft === null) return null;
  const field = fieldAt(result, path);
  return (
    <FieldEditor
      key={path}
      label={pathLabel(result.schema.name, path)}
      field={field}
      entry={draft.entries[path]}
      onEnter={(entry) => onDraft(enter(draft, path, field, entry))}
    />
  );
}

function Value({ field, entry }: { field: ExtractedField; entry: Entry | undefined }) {
  let value = fieldValue(field);
  let missing = field.missing_reason;
  if (entry !== undefined) {
    const parsed = parseValue(entry.text, field.value_type);
    value =
      parsed === null ? entry.text : fieldValue({ value: parsed, value_type: field.value_type });
    missing = entry.missing;
  }
  if (missing === null) return <span className="value">{value}</span>;
  return <span className="value missing">{tr.missing[missing]}</span>;
}

/** Değiştirilen alanda eski kaynak ve eski uyarı gösterilmez: ikisi de eski değere aittir. */
function Notes({ field, entry }: { field: ExtractedField; entry: Entry | undefined }) {
  if (entry !== undefined) return <small className="changed">{tr.review.edited}</small>;
  return (
    <>
      <Origin field={field} />
      <Codes field={field} />
    </>
  );
}

function Origin({ field }: { field: ExtractedField }) {
  if (field.value === null) return null;
  const { evidence, raw_value, confidence } = field;
  const parts = [];
  if (raw_value !== null && raw_value !== fieldValue(field)) {
    parts.push(`${tr.document.inDocument}: “${raw_value}”`);
  }
  if (evidence?.page) parts.push(`${tr.document.onPage(evidence.page)}, ${tr.source[evidence.source]}`);
  else parts.push(evidence ? tr.source[evidence.source] : tr.document.noSource);
  if (confidence !== null) parts.push(`${tr.document.confidence}: %${Math.round(confidence * 100)}`);
  return <small>{parts.join(" · ")}</small>;
}

function Codes({ field }: { field: ExtractedField }) {
  return field.validation.codes.map((code) => (
    <small key={code} className="code">
      {tr.reason[code]}
    </small>
  ));
}

function Table(props: Omit<PanelProps, "children"> & { table: string }) {
  const { result, table, selected, onSelect, draft, onDraft } = props;
  const schema = result.schema.name;
  const columns = result.schema.columns[table] ?? [];
  const count = result.tables[table]?.length ?? 0;
  const own = (row: string) => row.startsWith(`${table}[`);
  const rows = [
    ...Array.from({ length: count }, (_, index) => `${table}[${index}]`),
    ...draft.added.filter(own),
  ];
  const number = (type: string) =>
    type === "decimal" || type === "integer" ? "number" : undefined;

  function change(next: Draft, row: string) {
    if (selected !== null && rowOf(selected) === row) onSelect(null);
    onDraft?.(next);
  }

  return (
    <>
      <h2 id={`tablo-${table}`}>{fieldLabel(schema, table)}</h2>
      {rows.length === 0 ? (
        <p>{tr.document.noRows}</p>
      ) : (
        <div className="scroll" tabIndex={0} role="region" aria-labelledby={`tablo-${table}`}>
          <table className="rows">
            <thead>
              <tr>
                {columns.map(({ name, value_type }) => (
                  <th key={name} scope="col" className={number(value_type)}>
                    {fieldLabel(schema, name, table)}
                  </th>
                ))}
                {onDraft && (
                  <th scope="col">
                    <span className="hidden">{tr.review.rowActions}</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, position) => {
                const removed = draft.removed.includes(row);
                return (
                  <tr key={row} className={removed ? "removed" : undefined}>
                    {columns.map(({ name, value_type }) => {
                      const path = `${row}.${name}`;
                      const field = fieldAt(result, path);
                      const entry = draft.entries[path];
                      return (
                        <td key={name} className={number(value_type)}>
                          <button
                            type="button"
                            data-path={path}
                            disabled={removed}
                            aria-pressed={selected === path}
                            onClick={() => onSelect(path)}
                            className={style(field, entry)}
                          >
                            <Value field={field} entry={entry} />
                            {entry ? (
                              <small className="changed">{tr.review.editedCell}</small>
                            ) : (
                              <Codes field={field} />
                            )}
                          </button>
                        </td>
                      );
                    })}
                    {onDraft && (
                      <td>
                        <button
                          type="button"
                          className="quiet"
                          aria-label={
                            removed
                              ? tr.review.restoreRow(position + 1)
                              : tr.review.removeRow(position + 1)
                          }
                          onClick={() =>
                            change(removed ? restoreRow(draft, row) : removeRow(draft, row), row)
                          }
                        >
                          {removed ? tr.review.restore : tr.review.remove}
                        </button>
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {selected !== null && own(selected) && <Editor {...props} path={selected} />}
      {onDraft && (
        <button type="button" onClick={() => onDraft(addRow(draft, table, count))}>
          {tr.review.addRow}
        </button>
      )}
    </>
  );
}
