"use client";

import { useId, useRef, useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { Flow, SchemaVersion } from "@/lib/contract";
import {
  hasRepeatedNames,
  toDefinition,
  toDraft,
  type Entry,
  type Kind,
  type SchemaDraft,
} from "@/lib/schema-draft";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

const KINDS = Object.entries(tr.types.kinds) as [Kind, string][];
const LONGEST_LABEL = 60;

let lastKey = 0;
const blank = (): Entry => ({ key: ++lastKey, label: "", kind: "string", required: false });

interface Props {
  /** Düzenlenen tür; yoksa yeni tür açılır. */
  edited?: { flow: Flow; schema: SchemaVersion };
  onSaved: (name: string) => void;
  onCancel: () => void;
}

/** Yeni türde şema yayımlanır, aynı adla bir dosya açılır. Düzenlemede dosya yeni sürüme geçer. */
export function TypeForm({ edited, onSaved, onCancel }: Props) {
  const session = useSession();
  const id = useId();
  const [draft, setDraft] = useState<SchemaDraft>(() =>
    edited === undefined
      ? { title: "", fields: [blank(), blank(), blank()], table: null }
      : toDraft(edited.flow.name, edited.schema.definition),
  );
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  /** Şema yayımlanıp dosya açılamadıysa yeniden denemede aynı şema kullanılır. */
  const published = useRef<{ content: string; schema: SchemaVersion } | null>(
    edited === undefined
      ? null
      : { content: contentOf(draft, edited.schema), schema: edited.schema },
  );
  const { table } = draft;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (hasRepeatedNames(draft)) return setFailure(tr.types.repeated);
    setBusy(true);
    setFailure(null);
    const definition = toDefinition(draft, edited?.schema.definition);
    const content = JSON.stringify(definition);
    const name = draft.title.trim();
    try {
      if (published.current?.content !== content) {
        const save = edited === undefined ? api.createSchema : api.reviseSchema;
        const schema = await save(definition, session.csrf_token);
        published.current = { content, schema };
      }
      const active_schema_version_id = published.current.schema.id;
      const flow = { name, active_schema_version_id };
      if (edited === undefined) await api.createFlow(flow, session.csrf_token);
      else await api.updateFlow(edited.flow.id, flow, session.csrf_token);
      onSaved(name);
    } catch (error) {
      if (handleSignedOut(error)) return;
      const made = published.current?.content === content;
      setFailure(explain(error, made));
      setBusy(false);
    }
  }

  return (
    <form className="settings type-form" onSubmit={(event) => void submit(event)}>
      {edited !== undefined && (
        <>
          <h2>{tr.types.editTitle(edited.flow.name)}</h2>
          <p>{tr.types.editHint}</p>
        </>
      )}
      <label htmlFor={`${id}-name`}>{tr.types.name}</label>
      <input
        id={`${id}-name`}
        aria-describedby={`${id}-hint`}
        value={draft.title}
        maxLength={LONGEST_LABEL}
        pattern=".*\S.*"
        required
        autoFocus
        onChange={(event) => setDraft({ ...draft, title: event.target.value })}
      />
      <p id={`${id}-hint`}>{tr.types.nameHint}</p>
      <Entries
        legend={tr.types.fieldsTitle}
        entries={draft.fields}
        words={{
          label: tr.types.field,
          kind: tr.types.kind,
          remove: tr.types.removeField,
          add: tr.types.addField,
        }}
        withRequired
        onChange={(fields) => setDraft({ ...draft, fields })}
      />
      <h2>{tr.types.tableTitle}</h2>
      <p>{tr.types.tableHint}</p>
      {table === null ? (
        <button
          type="button"
          onClick={() => setDraft({ ...draft, table: { label: "", columns: [blank(), blank()] } })}
        >
          {tr.types.tableAdd}
        </button>
      ) : (
        <>
          <label htmlFor={`${id}-table`}>{tr.types.tableName}</label>
          <input
            id={`${id}-table`}
            value={table.label}
            maxLength={LONGEST_LABEL}
            pattern=".*\S.*"
            required
            onChange={(event) =>
              setDraft({ ...draft, table: { ...table, label: event.target.value } })
            }
          />
          <Entries
            legend={tr.types.columnsTitle}
            entries={table.columns}
            words={{
              label: tr.types.column,
              kind: tr.types.columnKind,
              remove: tr.types.removeColumn,
              add: tr.types.addColumn,
            }}
            onChange={(columns) => setDraft({ ...draft, table: { ...table, columns } })}
          />
          <button
            type="button"
            className="quiet"
            onClick={() => setDraft({ ...draft, table: null })}
          >
            {tr.types.tableRemove}
          </button>
        </>
      )}
      {failure !== null && <Notice kind="error">{failure}</Notice>}
      <span className="actions">
        <button type="submit" className="primary" disabled={busy}>
          {edited === undefined ? tr.types.create : tr.types.save}
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>
          {tr.types.cancel}
        </button>
      </span>
    </form>
  );
}

const contentOf = (draft: SchemaDraft, { definition }: SchemaVersion) =>
  JSON.stringify(toDefinition(draft, definition));

function explain(error: unknown, made: boolean): string {
  if (!(error instanceof ApiFailure)) return failureMessage(error);
  if (error.status === 422) return tr.types.invalid;
  if (error.code !== "INVALID_STATE") return failureMessage(error);
  return made ? tr.flows.full : tr.types.taken;
}

interface EntriesProps {
  legend: string;
  entries: Entry[];
  words: {
    label: (index: number) => string;
    kind: (index: number) => string;
    remove: (index: number) => string;
    add: string;
  };
  withRequired?: boolean;
  onChange: (entries: Entry[]) => void;
}

function Entries({ legend, entries, words, withRequired = false, onChange }: EntriesProps) {
  const change = (key: number, update: Partial<Entry>) =>
    onChange(entries.map((entry) => (entry.key === key ? { ...entry, ...update } : entry)));
  return (
    <fieldset>
      <legend>{legend}</legend>
      {entries.map(({ key, label, kind, required }, index) => (
        <div key={key} className="entry">
          <input
            aria-label={words.label(index + 1)}
            value={label}
            maxLength={LONGEST_LABEL}
            pattern=".*\S.*"
            required
            onChange={(event) => change(key, { label: event.target.value })}
          />
          <select
            aria-label={words.kind(index + 1)}
            value={kind}
            onChange={(event) => change(key, { kind: event.target.value as Kind })}
          >
            {KINDS.map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </select>
          {withRequired && (
            <label className="check">
              <input
                type="checkbox"
                aria-label={tr.types.requiredOf(index + 1)}
                checked={required}
                onChange={(event) => change(key, { required: event.target.checked })}
              />
              {tr.types.required}
            </label>
          )}
          <button
            type="button"
            className="quiet"
            aria-label={words.remove(index + 1)}
            disabled={entries.length === 1}
            onClick={() => onChange(entries.filter((entry) => entry.key !== key))}
          >
            {tr.types.remove}
          </button>
        </div>
      ))}
      <button type="button" onClick={() => onChange([...entries, blank()])}>
        {words.add}
      </button>
    </fieldset>
  );
}
