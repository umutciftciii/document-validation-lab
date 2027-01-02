"use client";

import { useId, useState, type FormEvent } from "react";

import { api } from "@/lib/api";
import type { ApiKey, ApiScope } from "@/lib/contract";
import { timestamp } from "@/lib/format";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { OneTimeValue } from "./one-time-value";
import { useSession } from "./session";
import { useManaged } from "./use-managed";

const SCOPES = Object.keys(tr.scope) as ApiScope[];
/** Belge gönderip sonucunu okuyan bir program için yeterli olanlar. */
const COMMON: ApiScope[] = ["documents:write", "documents:read", "results:read", "flows:read"];
const LIFETIMES = [30, 90, 365];
const DAY = 24 * 60 * 60 * 1000;

const usable = ({ revoked_at, expires_at }: ApiKey) =>
  revoked_at === null && (expires_at === null || Date.parse(expires_at) > Date.now());

export function ApiKeys() {
  const session = useSession();
  const manager = session.role === "owner" || session.role === "admin";
  const { loaded, failure, message, secret, busy, act, retry } = useManaged(api.apiKeys, {
    allowed: manager,
    messages: { 404: tr.apiKeys.gone, 422: tr.apiKeys.invalid },
  });
  const [revoking, setRevoking] = useState<ApiKey | null>(null);

  if (!manager) return <p>{tr.apiKeys.readOnly}</p>;
  const csrf = session.csrf_token;
  const active = loaded?.filter(usable) ?? [];
  const closed = loaded?.filter((key) => !usable(key)) ?? [];
  return (
    <>
      <div className="feedback">
        {failure !== null && (
          <Notice kind="error" onRetry={retry}>
            {failure}
          </Notice>
        )}
        {message !== null && <Notice kind="info">{message}</Notice>}
        {secret !== null && <OneTimeValue key={secret.value} {...secret} />}
        {revoking !== null && (
          <div className="confirm" role="group" aria-label={tr.apiKeys.revokeOf(revoking.name)}>
            <p>{tr.apiKeys.revokeWarning(revoking.name)}</p>
            <button type="button" disabled={busy} autoFocus onClick={() => setRevoking(null)}>
              {tr.apiKeys.cancel}
            </button>
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  await api.revokeApiKey(revoking.id, csrf);
                  return tr.apiKeys.revoked(revoking.name);
                }).then(() => setRevoking(null))
              }
            >
              {tr.apiKeys.revokeConfirm}
            </button>
          </div>
        )}
      </div>
      {loaded !== null && (
        <>
          <p>{tr.apiKeys.hint}</p>
          {active.length === 0 ? (
            <p>{tr.apiKeys.none}</p>
          ) : (
            <KeyTable keys={active} busy={busy || revoking !== null} onRevoke={setRevoking} />
          )}
          <section className="flows" aria-labelledby="new-key">
            <h2 id="new-key">{tr.apiKeys.add}</h2>
            <KeyForm
              busy={busy}
              onCreate={(name, scopes, days) =>
                act(async () => {
                  const expires_at =
                    days === null ? null : new Date(Date.now() + days * DAY).toISOString();
                  const created = await api.createApiKey({ name, scopes, expires_at }, csrf);
                  return {
                    label: tr.apiKeys.secretOf(created.api_key.name),
                    hint: tr.apiKeys.secretHint,
                    value: created.secret,
                  };
                })
              }
            />
          </section>
          {closed.length > 0 && (
            <details>
              <summary>{tr.apiKeys.closed(closed.length)}</summary>
              <KeyTable keys={closed} />
            </details>
          )}
        </>
      )}
    </>
  );
}

interface KeyTableProps {
  keys: ApiKey[];
  busy?: boolean;
  /** Yoksa anahtarlar zaten kapalıdır. */
  onRevoke?: (key: ApiKey) => void;
}

function KeyTable({ keys, busy, onRevoke }: KeyTableProps) {
  return (
    <div className="scroll">
      <table className="documents">
        <thead>
          <tr>
            <th scope="col">{tr.apiKeys.name}</th>
            <th scope="col">{tr.apiKeys.scopes}</th>
            <th scope="col">{tr.apiKeys.creator}</th>
            <th scope="col">{tr.apiKeys.lastUsed}</th>
            <th scope="col">{onRevoke ? tr.apiKeys.expires : tr.apiKeys.closedAt}</th>
            {onRevoke && <th scope="col">{tr.apiKeys.actions}</th>}
          </tr>
        </thead>
        <tbody>
          {keys.map((key) => (
            <tr key={key.id}>
              <th scope="row">
                {key.name}
                <small>
                  <code>{key.prefix}…</code>
                </small>
              </th>
              <td>{key.scopes.map((scope) => tr.scope[scope]).join(", ")}</td>
              <td data-label={tr.apiKeys.creator}>
                {key.created_by ?? tr.apiKeys.formerMember}
                <small>{timestamp(key.created_at)}</small>
              </td>
              <td data-label={tr.apiKeys.lastUsed}>
                {key.last_used_at === null ? tr.apiKeys.never : timestamp(key.last_used_at)}
              </td>
              <td data-label={onRevoke ? tr.apiKeys.expires : tr.apiKeys.closedAt}>{ending(key)}</td>
              {onRevoke && (
                <td>
                  <button
                    type="button"
                    className="danger"
                    aria-label={tr.apiKeys.revokeOf(key.name)}
                    disabled={busy}
                    onClick={() => onRevoke(key)}
                  >
                    {tr.apiKeys.revoke}
                  </button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ending({ revoked_at, expires_at }: ApiKey): string {
  if (revoked_at !== null) return tr.apiKeys.revokedAt(timestamp(revoked_at));
  return expires_at === null ? tr.apiKeys.unlimited : timestamp(expires_at);
}

interface KeyFormProps {
  busy: boolean;
  onCreate: (name: string, scopes: ApiScope[], days: number | null) => Promise<boolean>;
}

function KeyForm({ busy, onCreate }: KeyFormProps) {
  const id = useId();
  const [scopes, setScopes] = useState<ApiScope[]>(COMMON);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const days = Number(values.get("days")) || null;
    if (await onCreate(String(values.get("name")).trim(), scopes, days)) {
      form.reset();
      setScopes(COMMON);
    }
  }

  return (
    <form className="settings" onSubmit={submit} method="post">
      <label htmlFor={`${id}-name`}>{tr.apiKeys.name}</label>
      <input
        id={`${id}-name`}
        name="name"
        autoComplete="off"
        required
        maxLength={120}
        aria-describedby={`${id}-hint`}
      />
      <p id={`${id}-hint`}>{tr.apiKeys.nameHint}</p>
      <fieldset>
        <legend>{tr.apiKeys.scopes}</legend>
        {SCOPES.map((scope) => (
          <label key={scope} className="check">
            <input
              type="checkbox"
              checked={scopes.includes(scope)}
              onChange={({ target }) =>
                setScopes(SCOPES.filter((s) => (s === scope ? target.checked : scopes.includes(s))))
              }
            />
            {tr.scope[scope]}
          </label>
        ))}
      </fieldset>
      <label htmlFor={`${id}-days`}>{tr.apiKeys.lifetime}</label>
      <select id={`${id}-days`} name="days" defaultValue="365">
        {LIFETIMES.map((days) => (
          <option key={days} value={days}>
            {tr.apiKeys.days(days)}
          </option>
        ))}
        <option value="">{tr.apiKeys.unlimited}</option>
      </select>
      <button type="submit" className="primary" disabled={busy || scopes.length === 0}>
        {tr.apiKeys.create}
      </button>
    </form>
  );
}
