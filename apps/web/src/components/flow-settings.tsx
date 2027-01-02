"use client";

import { useEffect, useId, useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { Flow, SchemaVersion } from "@/lib/contract";
import { documentTypeLabel } from "@/messages/schema-labels";
import { tr } from "@/messages/tr";

import { useFiling } from "./filing";
import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

interface Loaded {
  flows: Flow[];
  schemas: SchemaVersion[];
}

interface Values {
  name: string;
  active_schema_version_id: string;
  retention_days: number | null;
}

function schemaLabel(schema: SchemaVersion | undefined): string {
  if (schema === undefined) return "–";
  const { document_type, name, version } = schema.definition;
  return tr.flows.schemaVersion(documentTypeLabel(document_type), name, version);
}

function explain(error: unknown): string {
  if (!(error instanceof ApiFailure)) return failureMessage(error);
  if (error.status === 422) return tr.flows.invalid;
  return error.code === "INVALID_STATE" ? tr.flows.full : error.message;
}

export function FlowSettings() {
  const session = useSession();
  const { reload } = useFiling();
  const editable = session.role === "owner" || session.role === "admin";
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  /** Açık form: bir Flow'un kimliği veya yenisi için "new". */
  const [editing, setEditing] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    Promise.all([api.flows(signal), api.schemas(signal)]).then(
      ([flows, schemas]) => {
        setFailure(null);
        setLoaded({ flows: flows.items, schemas });
      },
      (error: unknown) => {
        if (!signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
      },
    );
    return () => controller.abort();
  }, [attempt]);

  async function send(request: () => Promise<Flow>) {
    setBusy(true);
    setSaved(null);
    setFailure(null);
    try {
      const flow = await request();
      reload();
      setLoaded((value) => {
        if (value === null) return value;
        const known = value.flows.some(({ id }) => id === flow.id);
        const flows = known
          ? value.flows.map((item) => (item.id === flow.id ? flow : item))
          : [flow, ...value.flows];
        return { ...value, flows };
      });
      setSaved(flow.name);
      setEditing(null);
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(explain(error));
    }
    setBusy(false);
  }

  function open(target: string | null) {
    setEditing(target);
    setSaved(null);
    setFailure(null);
  }

  const edited = loaded?.flows.find(({ id }) => id === editing);
  return (
    <section className="flows" aria-labelledby="flows-title">
      <div className="heading">
        <h2 id="flows-title">{tr.flows.title}</h2>
        {editable && loaded !== null && editing === null && (
          <button type="button" onClick={() => open("new")}>
            {tr.flows.add}
          </button>
        )}
      </div>
      <p>{tr.flows.hint}</p>
      {failure !== null && (
        <Notice
          kind="error"
          onRetry={loaded === null ? () => setAttempt(attempt + 1) : undefined}
        >
          {failure}
        </Notice>
      )}
      {saved !== null && <Notice kind="info">{tr.flows.saved(saved)}</Notice>}
      {loaded !== null && editing !== null && (
        <FlowForm
          key={editing}
          flow={edited}
          schemas={loaded.schemas}
          busy={busy}
          onCancel={() => open(null)}
          onSave={({ retention_days, ...values }) =>
            void send(() =>
              edited === undefined
                ? api.createFlow(
                    { ...values, ...(retention_days !== null && { retention_days }) },
                    session.csrf_token,
                  )
                : api.updateFlow(edited.id, { ...values, retention_days }, session.csrf_token),
            )
          }
        />
      )}
      {loaded !== null && loaded.flows.length > 0 && (
        <div className="scroll">
          <table className="documents">
            <thead>
              <tr>
                <th scope="col">{tr.flows.name}</th>
                <th scope="col">{tr.flows.schema}</th>
                <th scope="col">{tr.flows.retention}</th>
                <th scope="col">{tr.flows.status}</th>
                {editable && <th scope="col">{tr.flows.actions}</th>}
              </tr>
            </thead>
            <tbody>
              {loaded.flows.map((flow) => {
                const active = flow.status === "active";
                const status = active ? "archived" : "active";
                return (
                  <tr key={flow.id}>
                    <th scope="row">{flow.name}</th>
                    <td>
                      {schemaLabel(
                        loaded.schemas.find(({ id }) => id === flow.active_schema_version_id),
                      )}
                    </td>
                    <td>
                      {flow.retention_days === null
                        ? tr.flows.default
                        : tr.flows.days(flow.retention_days)}
                    </td>
                    <td>
                      <span className="badge">{active ? tr.flows.active : tr.flows.archived}</span>
                    </td>
                    {editable && (
                      <td>
                        <span className="actions">
                          <button
                            type="button"
                            aria-label={tr.flows.editOf(flow.name)}
                            disabled={busy || editing !== null}
                            onClick={() => open(flow.id)}
                          >
                            {tr.flows.edit}
                          </button>
                          <button
                            type="button"
                            aria-label={
                              active ? tr.flows.archiveOf(flow.name) : tr.flows.activateOf(flow.name)
                            }
                            disabled={busy || editing !== null}
                            onClick={() =>
                              void send(() => api.updateFlow(flow.id, { status }, session.csrf_token))
                            }
                          >
                            {active ? tr.flows.archive : tr.flows.activate}
                          </button>
                        </span>
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

interface FlowFormProps {
  flow: Flow | undefined;
  schemas: SchemaVersion[];
  busy: boolean;
  onSave: (values: Values) => void;
  onCancel: () => void;
}

function FlowForm({ flow, schemas, busy, onSave, onCancel }: FlowFormProps) {
  const id = useId();
  const [name, setName] = useState(flow?.name ?? "");
  const [schema, setSchema] = useState(flow?.active_schema_version_id ?? schemas[0]?.id ?? "");
  const [days, setDays] = useState(flow?.retention_days?.toString() ?? "");

  function save(event: FormEvent) {
    event.preventDefault();
    onSave({
      name: name.trim(),
      active_schema_version_id: schema,
      retention_days: days === "" ? null : Number(days),
    });
  }

  return (
    <form className="settings" onSubmit={save}>
      <label htmlFor={`${id}-name`}>{tr.flows.name}</label>
      <input
        id={`${id}-name`}
        value={name}
        maxLength={120}
        required
        pattern=".*\S.*"
        autoComplete="off"
        autoFocus
        onChange={(event) => setName(event.target.value)}
      />
      <label htmlFor={`${id}-schema`}>{tr.flows.schema}</label>
      <select
        id={`${id}-schema`}
        aria-describedby={flow === undefined ? undefined : `${id}-schema-hint`}
        value={schema}
        required
        onChange={(event) => setSchema(event.target.value)}
      >
        {schemas.map((version) => (
          <option key={version.id} value={version.id}>
            {schemaLabel(version)}
          </option>
        ))}
      </select>
      {flow !== undefined && <p id={`${id}-schema-hint`}>{tr.flows.schemaHint}</p>}
      <label htmlFor={`${id}-days`}>{tr.flows.retention}</label>
      <input
        id={`${id}-days`}
        aria-describedby={`${id}-days-hint`}
        type="number"
        min={1}
        max={3650}
        step={1}
        value={days}
        onChange={(event) => setDays(event.target.value)}
      />
      <p id={`${id}-days-hint`}>{tr.flows.retentionHint}</p>
      <span className="actions">
        <button type="submit" className="primary" disabled={busy}>
          {flow === undefined ? tr.flows.create : tr.flows.save}
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>
          {tr.flows.cancel}
        </button>
      </span>
    </form>
  );
}
