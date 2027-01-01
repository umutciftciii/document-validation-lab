"use client";

import { useId } from "react";

import type { ExtractedField, MissingReason } from "@/lib/contract";
import { entryOf, type Entry } from "@/lib/draft";
import { parseValue } from "@/lib/parse";
import { tr } from "@/messages/tr";

const REASONS: MissingReason[] = ["not_found", "illegible", "not_applicable"];

interface FieldEditorProps {
  label: string;
  field: ExtractedField;
  entry: Entry | undefined;
  onEnter: (entry: Entry) => void;
}

/** Seçili alanın düzeltme kutusu. Yazılan her harf taslağa geçer; kaydetmek ayrı adımdır. */
export function FieldEditor({ label, field, entry, onEnter }: FieldEditorProps) {
  const id = useId();
  const before = entryOf(field);
  const shown = entry ?? before;
  const wrong =
    entry !== undefined &&
    entry.missing === null &&
    parseValue(entry.text, field.value_type) === null;
  return (
    <div className="editor">
      <label htmlFor={`${id}-value`}>{tr.review.newValue(label)}</label>
      <input
        id={`${id}-value`}
        autoComplete="off"
        maxLength={2000}
        inputMode={field.value_type === "decimal" ? "decimal" : undefined}
        value={shown.text}
        aria-invalid={wrong}
        aria-describedby={wrong ? `${id}-wrong` : undefined}
        onChange={(event) =>
          onEnter(
            event.target.value === "" && before.missing !== null
              ? before
              : { text: event.target.value, missing: null },
          )
        }
      />
      <label htmlFor={`${id}-presence`}>{tr.review.presence}</label>
      <select
        id={`${id}-presence`}
        value={shown.missing ?? ""}
        onChange={(event) => {
          const missing = (event.target.value || null) as MissingReason | null;
          onEnter({ text: missing === null ? before.text : "", missing });
        }}
      >
        <option value="">{tr.review.present}</option>
        {[...new Set([...REASONS, ...(before.missing === null ? [] : [before.missing])])].map(
          (reason) => (
            <option key={reason} value={reason}>
              {tr.missing[reason]}
            </option>
          ),
        )}
      </select>
      {wrong && (
        <p id={`${id}-wrong`} className="code" role="alert">
          {tr.review.wrongFormat[field.value_type]}
        </p>
      )}
      {entry !== undefined && (
        <button type="button" className="quiet" onClick={() => onEnter(before)}>
          {tr.review.undo}
        </button>
      )}
    </div>
  );
}
