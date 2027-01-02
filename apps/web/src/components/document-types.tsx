"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api, failureMessage } from "@/lib/api";
import type { Flow, SchemaExample, SchemaVersion } from "@/lib/contract";
import { tr } from "@/messages/tr";

import { toneOf, useFiling } from "./filing";
import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";
import { TypeForm } from "./type-form";

/** Belge türleri: her dosyanın okuduğu alanlar ve tanıtılmış örnekleri. */
export function DocumentTypes() {
  const session = useSession();
  const { flows, schemas, reload } = useFiling();
  const [adding, setAdding] = useState(false);
  const [created, setCreated] = useState<string | null>(null);
  const manager = session.role === "owner" || session.role === "admin";

  return (
    <>
      <div className="heading">
        <h1>{tr.types.title}</h1>
        {manager && !adding && (
          <button
            type="button"
            className="primary"
            onClick={() => {
              setCreated(null);
              setAdding(true);
            }}
          >
            {tr.types.add}
          </button>
        )}
      </div>
      <p>{tr.types.hint}</p>
      {created !== null && <Notice kind="info">{tr.types.created(created)}</Notice>}
      {adding && (
        <TypeForm
          onCancel={() => setAdding(false)}
          onCreated={(name) => {
            setCreated(name);
            setAdding(false);
            reload();
          }}
        />
      )}
      {!adding && (
        <>
          {flows.length === 0 && <p>{tr.types.empty}</p>}
          <ul className="types">
            {flows.map((flow) => (
              <TypeFolder
                key={flow.id}
                flow={flow}
                schema={schemas.find(({ id }) => id === flow.active_schema_version_id)}
                tone={toneOf(flows, flow.id)}
                manager={manager}
              />
            ))}
          </ul>
          {manager && (
            <section className="steps" aria-labelledby="steps-title">
              <h2 id="steps-title">{tr.types.stepsTitle}</h2>
              <ol>
                {tr.types.steps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </section>
          )}
        </>
      )}
    </>
  );
}

interface FolderProps {
  flow: Flow;
  schema: SchemaVersion | undefined;
  tone: string;
  manager: boolean;
}

function TypeFolder({ flow, schema, tone, manager }: FolderProps) {
  const session = useSession();
  const { choose } = useFiling();
  const [examples, setExamples] = useState<SchemaExample[] | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState<SchemaExample | null>(null);
  const schemaId = flow.active_schema_version_id;

  useEffect(() => {
    const controller = new AbortController();
    api.examples(schemaId, controller.signal).then(setExamples, (error: unknown) => {
      if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
    });
    return () => controller.abort();
  }, [schemaId]);

  async function remove(id: string) {
    setBusy(true);
    setFailure(null);
    try {
      await api.removeExample(schemaId, id, session.csrf_token);
      setExamples((known) => known?.filter((example) => example.id !== id) ?? null);
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(failureMessage(error));
    }
    setBusy(false);
    setRemoving(null);
  }

  return (
    <li className={`type ${tone}`}>
      <h2>{flow.name}</h2>
      <p>
        {schema !== undefined &&
          tr.types.fields(schema.definition.fields.length, schema.definition.tables.length)}
        <br />
        {examples !== null && tr.types.examples(examples.length)}
      </p>
      {examples !== null && examples.length > 0 && (
        <details>
          <summary>{tr.types.show}</summary>
          <ul>
            {examples.map((example) => (
              <li key={example.id}>
                <Link href={`/belgeler/${example.document_id}`}>{example.filename}</Link>
                {manager && (
                  <button
                    type="button"
                    className="quiet"
                    disabled={busy}
                    aria-label={tr.types.removeOf(example.filename)}
                    onClick={() => setRemoving(example)}
                  >
                    {tr.types.remove}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {removing !== null && (
        <div className="confirm" role="group" aria-label={tr.types.removeOf(removing.filename)}>
          <p>{tr.types.removeWarning(removing.filename)}</p>
          <button type="button" disabled={busy} autoFocus onClick={() => setRemoving(null)}>
            {tr.types.cancel}
          </button>
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() => void remove(removing.id)}
          >
            {tr.types.remove}
          </button>
        </div>
      )}
      {failure !== null && <Notice kind="error">{failure}</Notice>}
      {manager && (
        <Link
          href="/"
          className="action"
          aria-label={tr.types.uploadOf(flow.name)}
          onClick={() => choose(flow.id)}
        >
          {tr.types.upload}
        </Link>
      )}
    </li>
  );
}
