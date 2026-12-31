"use client";

import { useEffect, useRef } from "react";

import type { ExtractedField, ExtractionResult } from "@/lib/contract";
import { fieldValue } from "@/lib/format";
import { fieldLabel } from "@/messages/schema-labels";
import { tr } from "@/messages/tr";

interface Selection {
  selected: string | null;
  onSelect: (path: string) => void;
}

export function FieldPanel({ result, selected, onSelect }: Selection & { result: ExtractionResult }) {
  const panel = useRef<HTMLElement>(null);
  const schema = result.schema.name;
  const fields = Object.entries(result.fields);
  const tables = Object.entries(result.tables);

  useEffect(() => {
    panel.current?.querySelector("[aria-pressed=true]")?.scrollIntoView?.({ block: "nearest" });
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
        {fields.map(([name, field]) => (
          <li key={name}>
            <button
              type="button"
              data-path={name}
              aria-pressed={selected === name}
              onClick={() => onSelect(name)}
              className={field.validation.passed ? undefined : "problem"}
            >
              <span className="label">{fieldLabel(schema, name)}</span>
              <Value field={field} />
              <Origin field={field} />
              <Codes field={field} />
            </button>
          </li>
        ))}
      </ul>
      {tables.map(([table, rows]) => (
        <Table key={table} {...{ schema, table, rows, selected, onSelect }} />
      ))}
    </section>
  );
}

function Value({ field }: { field: ExtractedField }) {
  const value = fieldValue(field);
  if (value !== null) return <span className="value">{value}</span>;
  return <span className="value missing">{field.missing_reason && tr.missing[field.missing_reason]}</span>;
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

interface TableProps extends Selection {
  schema: string;
  table: string;
  rows: ExtractionResult["tables"][string];
}

function Table({ schema, table, rows, selected, onSelect }: TableProps) {
  const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
  const numeric = (name: string) =>
    ["decimal", "integer"].includes(rows.find((row) => row[name])?.[name]?.value_type ?? "");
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
                {columns.map((name) => (
                  <th key={name} scope="col" className={numeric(name) ? "number" : undefined}>
                    {fieldLabel(schema, name, table)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={index}>
                  {columns.map((name) => {
                    const field = row[name];
                    const path = `${table}[${index}].${name}`;
                    return (
                      <td key={name} className={numeric(name) ? "number" : undefined}>
                        {field && (
                          <button
                            type="button"
                            data-path={path}
                            aria-pressed={selected === path}
                            onClick={() => onSelect(path)}
                            className={field.validation.passed ? undefined : "problem"}
                          >
                            <Value field={field} />
                            <Codes field={field} />
                          </button>
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
