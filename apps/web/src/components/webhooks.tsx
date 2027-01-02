"use client";

import Link from "next/link";
import { useCallback, useId, useState, type FormEvent } from "react";

import { api } from "@/lib/api";
import type { Webhook, WebhookDelivery, WebhookEventType } from "@/lib/contract";
import { timestamp } from "@/lib/format";
import { tr } from "@/messages/tr";

import { CheckList } from "./check-list";
import { Notice } from "./notice";
import { OneTimeValue } from "./one-time-value";
import { useSession } from "./session";
import { useManaged } from "./use-managed";

const EVENTS = Object.keys(tr.webhookEvent) as WebhookEventType[];
const ROLES = ["owner", "admin", "developer"];

export function Webhooks() {
  const session = useSession();
  const allowed = ROLES.includes(session.role);
  const { loaded, failure, message, secret, busy, act, retry } = useManaged(api.webhooks, {
    allowed,
    messages: { 404: tr.webhooks.gone, 422: tr.webhooks.invalid },
  });
  const [removing, setRemoving] = useState<Webhook | null>(null);
  const [rotating, setRotating] = useState<Webhook | null>(null);
  const [keepPrevious, setKeepPrevious] = useState(true);
  const keepId = useId();
  const [opened, setOpened] = useState<string | null>(null);

  if (!allowed) return <p>{tr.webhooks.readOnly}</p>;
  const csrf = session.csrf_token;
  const shown = loaded?.find(({ id }) => id === opened);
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
        {rotating !== null && (
          <div className="confirm" role="group" aria-label={tr.webhooks.rotateOf(rotating.url)}>
            <p>{tr.webhooks.rotateWarning(rotating.url)}</p>
            <label className="check">
              <input
                type="checkbox"
                checked={keepPrevious}
                disabled={busy}
                aria-describedby={keepId}
                onChange={(event) => setKeepPrevious(event.target.checked)}
              />
              {tr.webhooks.keepPrevious}
            </label>
            <p id={keepId}>{tr.webhooks.keepPreviousHint}</p>
            <button type="button" disabled={busy} autoFocus onClick={() => setRotating(null)}>
              {tr.webhooks.cancel}
            </button>
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  const rotated = await api.rotateWebhookSecret(rotating.id, keepPrevious, csrf);
                  return {
                    label: tr.webhooks.secretOf(rotated.webhook.url),
                    hint: tr.webhooks.secretHint,
                    value: rotated.secret,
                  };
                }).then(() => setRotating(null))
              }
            >
              {tr.webhooks.rotateConfirm}
            </button>
          </div>
        )}
        {removing !== null && (
          <div className="confirm" role="group" aria-label={tr.webhooks.removeOf(removing.url)}>
            <p>{tr.webhooks.removeWarning(removing.url)}</p>
            <button type="button" disabled={busy} autoFocus onClick={() => setRemoving(null)}>
              {tr.webhooks.cancel}
            </button>
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  await api.deleteWebhook(removing.id, csrf);
                  return tr.webhooks.removed(removing.url);
                }).then(() => setRemoving(null))
              }
            >
              {tr.webhooks.removeConfirm}
            </button>
          </div>
        )}
      </div>
      {loaded !== null && (
        <>
          <p>{tr.webhooks.hint}</p>
          {loaded.length === 0 ? (
            <p>{tr.webhooks.none}</p>
          ) : (
            <div className="scroll">
              <table className="documents">
                <thead>
                  <tr>
                    <th scope="col">{tr.webhooks.url}</th>
                    <th scope="col">{tr.webhooks.events}</th>
                    <th scope="col">{tr.webhooks.since}</th>
                    <th scope="col">{tr.webhooks.actions}</th>
                  </tr>
                </thead>
                <tbody>
                  {loaded.map((webhook) => (
                    <tr key={webhook.id}>
                      <th scope="row" className="address">
                        {webhook.url}
                        {webhook.previous_secret_expires_at !== null && (
                          <small>
                            {tr.webhooks.previousUntil(timestamp(webhook.previous_secret_expires_at))}
                          </small>
                        )}
                      </th>
                      <td>{webhook.subscribed_events.map((e) => tr.webhookEvent[e]).join(", ")}</td>
                      <td data-label={tr.webhooks.since}>{timestamp(webhook.created_at)}</td>
                      <td>
                        <span className="actions">
                          <button
                            type="button"
                            aria-label={tr.webhooks.deliveriesOf(webhook.url)}
                            aria-expanded={webhook.id === opened}
                            onClick={() => setOpened(webhook.id === opened ? null : webhook.id)}
                          >
                            {tr.webhooks.deliveries}
                          </button>
                          <button
                            type="button"
                            aria-label={tr.webhooks.rotateOf(webhook.url)}
                            disabled={busy || removing !== null || rotating !== null}
                            onClick={() => {
                              setKeepPrevious(true);
                              setRotating(webhook);
                            }}
                          >
                            {tr.webhooks.rotate}
                          </button>
                          <button
                            type="button"
                            className="danger"
                            aria-label={tr.webhooks.removeOf(webhook.url)}
                            disabled={busy || removing !== null || rotating !== null}
                            onClick={() => setRemoving(webhook)}
                          >
                            {tr.webhooks.remove}
                          </button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {shown && <Deliveries key={shown.id} webhook={shown} />}
          <section className="flows" aria-labelledby="new-webhook">
            <h2 id="new-webhook">{tr.webhooks.add}</h2>
            <WebhookForm
              busy={busy}
              onCreate={(url, subscribed_events) =>
                act(async () => {
                  const created = await api.createWebhook({ url, subscribed_events }, csrf);
                  return {
                    label: tr.webhooks.secretOf(created.webhook.url),
                    hint: tr.webhooks.secretHint,
                    value: created.secret,
                  };
                }, tr.webhooks.full)
              }
            />
          </section>
        </>
      )}
    </>
  );
}

function Deliveries({ webhook }: { webhook: Webhook }) {
  const title = useId();
  const { id, url } = webhook;
  const load = useCallback((signal: AbortSignal) => api.deliveries(id, signal), [id]);
  const { loaded, failure, reload } = useManaged(load, { allowed: true, messages: {} });
  return (
    <section className="flows" aria-labelledby={title}>
      <h2 id={title} className="address">
        {tr.webhooks.deliveriesOf(url)}
      </h2>
      <p>{tr.webhooks.deliveriesHint}</p>
      <span className="actions">
        <button type="button" onClick={reload}>
          {tr.webhooks.refresh}
        </button>
      </span>
      {failure !== null && <Notice kind="error">{failure}</Notice>}
      {loaded?.length === 0 && <p>{tr.webhooks.noDeliveries}</p>}
      {loaded !== null && loaded.length > 0 && (
        <div className="scroll">
          <table className="documents">
            <thead>
              <tr>
                <th scope="col">{tr.webhooks.event}</th>
                <th scope="col">{tr.webhooks.attempt}</th>
                <th scope="col">{tr.webhooks.outcome}</th>
                <th scope="col">{tr.webhooks.time}</th>
              </tr>
            </thead>
            <tbody>
              {loaded.map((delivery) => (
                <tr key={delivery.id}>
                  <th scope="row">
                    <Link href={`/belgeler/${delivery.document_id}`}>
                      {tr.webhookEvent[delivery.event_type]}
                    </Link>
                  </th>
                  <td data-label={tr.webhooks.attempt}>{delivery.attempt}</td>
                  <td>
                    {tr.delivery[delivery.status]}
                    <small>{detail(delivery)}</small>
                  </td>
                  <td data-label={tr.webhooks.time}>{timestamp(delivery.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function detail({ error, http_status, next_retry_at }: WebhookDelivery): string | null {
  if (next_retry_at !== null) return tr.webhooks.notBefore(timestamp(next_retry_at));
  if (error !== null) return tr.deliveryError[error];
  return http_status === null ? null : tr.webhooks.answered(http_status);
}

interface WebhookFormProps {
  busy: boolean;
  onCreate: (url: string, events: WebhookEventType[]) => Promise<boolean>;
}

function WebhookForm({ busy, onCreate }: WebhookFormProps) {
  const id = useId();
  const [events, setEvents] = useState(EVENTS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    if (await onCreate(String(new FormData(form).get("url")).trim(), events)) {
      form.reset();
      setEvents(EVENTS);
    }
  }

  return (
    <form className="settings" onSubmit={submit} method="post">
      <label htmlFor={`${id}-url`}>{tr.webhooks.url}</label>
      <input
        id={`${id}-url`}
        name="url"
        type="url"
        placeholder="https://"
        pattern="https://.+"
        title={tr.webhooks.urlHint}
        autoComplete="off"
        required
        maxLength={2048}
        aria-describedby={`${id}-hint`}
      />
      <p id={`${id}-hint`}>{tr.webhooks.urlHint}</p>
      <CheckList legend={tr.webhooks.events} labels={tr.webhookEvent} chosen={events} onChange={setEvents} />
      <button type="submit" className="primary" disabled={busy || events.length === 0}>
        {tr.webhooks.create}
      </button>
    </form>
  );
}
