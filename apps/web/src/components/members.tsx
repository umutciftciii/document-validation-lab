"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { Invitation, Member, Role } from "@/lib/contract";
import { timestamp } from "@/lib/format";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

interface Loaded {
  members: Member[];
  invitations: Invitation[];
}

interface OneTimeLink {
  label: string;
  url: string;
}

const ROLES = Object.keys(tr.role) as Role[];

export function Members() {
  const session = useSession();
  const manager = session.role === "owner" || session.role === "admin";
  /** Sahip rolünü yalnızca sahip verir. */
  const grantable = ROLES.filter((role) => role !== "owner" || session.role === "owner");
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [link, setLink] = useState<OneTimeLink | null>(null);
  const [removing, setRemoving] = useState<Member | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!manager) return;
    const controller = new AbortController();
    const { signal } = controller;
    Promise.all([api.members(signal), api.invitations(signal)]).then(
      ([members, invitations]) => setLoaded({ members, invitations }),
      (error: unknown) => {
        if (!signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
      },
    );
    return () => controller.abort();
  }, [manager, attempt]);

  function reload() {
    setAttempt((value) => value + 1);
  }

  /** `conflict`: 409 yanıtının bu işlemdeki anlamı. */
  async function act(conflict: string, action: () => Promise<string | null>): Promise<boolean> {
    setBusy(true);
    setFailure(null);
    setMessage(null);
    setLink(null);
    try {
      setMessage(await action());
      reload();
      return true;
    } catch (error) {
      if (handleSignedOut(error)) return false;
      const status = error instanceof ApiFailure ? error.status : 0;
      if (status === 404) reload();
      const known: Record<number, string> = {
        404: tr.members.gone,
        409: conflict,
        422: tr.members.invalid,
      };
      setFailure(known[status] ?? failureMessage(error));
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!manager) return <p>{tr.members.readOnly}</p>;
  const csrf = session.csrf_token;
  return (
    <>
      <div className="feedback">
        {failure !== null && (
          <Notice
            kind="error"
            onRetry={
              loaded === null
                ? () => {
                    setFailure(null);
                    reload();
                  }
                : undefined
            }
          >
            {failure}
          </Notice>
        )}
        {message !== null && <Notice kind="info">{message}</Notice>}
        {link !== null && <LinkBox key={link.url} {...link} />}
        {removing !== null && (
          <div className="confirm" role="group" aria-label={tr.members.removeOf(removing.email)}>
            <p>{tr.members.removeWarning(removing.email)}</p>
            <button type="button" disabled={busy} autoFocus onClick={() => setRemoving(null)}>
              {tr.members.cancel}
            </button>
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() =>
                void act(tr.members.lastOwner, async () => {
                  await api.removeMember(removing.id, csrf);
                  return tr.members.removed(removing.email);
                }).then(() => setRemoving(null))
              }
            >
              {tr.members.removeConfirm}
            </button>
          </div>
        )}
      </div>
      {loaded !== null && (
        <>
          <div className="scroll">
            <table className="documents">
              <thead>
                <tr>
                  <th scope="col">{tr.members.email}</th>
                  <th scope="col">{tr.members.role}</th>
                  <th scope="col">{tr.members.since}</th>
                  <th scope="col">{tr.members.actions}</th>
                </tr>
              </thead>
              <tbody>
                {loaded.members.map((member) => (
                  <MemberRow
                    key={`${member.id} ${member.role}`}
                    member={member}
                    self={member.id === session.user.id}
                    editable={member.role !== "owner" || session.role === "owner"}
                    roles={grantable}
                    busy={busy || removing !== null}
                    onRole={(role) =>
                      void act(tr.members.lastOwner, async () => {
                        await api.changeRole(member.id, role, csrf);
                        return tr.members.roleSaved(member.email);
                      })
                    }
                    onReset={() =>
                      void act(tr.members.shared, async () => {
                        const { token } = await api.createPasswordReset(member.id, csrf);
                        setLink(oneTimeLink(tr.members.resetLink(member.email), "parola", token));
                        return null;
                      })
                    }
                    onClose={() =>
                      void act(failureMessage(null), async () => {
                        await api.closeSessions(member.id, csrf);
                        return tr.members.closed(member.email);
                      })
                    }
                    onRemove={() => setRemoving(member)}
                  />
                ))}
              </tbody>
            </table>
          </div>
          <section className="flows" aria-labelledby="invite-title">
            <h2 id="invite-title">{tr.members.invite}</h2>
            <p>{tr.members.inviteHint}</p>
            <InviteForm
              roles={grantable}
              busy={busy}
              onInvite={(email, role) =>
                act(tr.members.notInvited, async () => {
                  const { invitation, token } = await api.invite({ email, role }, csrf);
                  setLink(
                    oneTimeLink(tr.members.invitationLink(invitation.email), "davet", token),
                  );
                  return null;
                })
              }
            />
          </section>
          <section className="flows" aria-labelledby="pending-title">
            <h2 id="pending-title">{tr.members.pending}</h2>
            {loaded.invitations.length === 0 ? (
              <p>{tr.members.noPending}</p>
            ) : (
              <div className="scroll">
                <table className="documents">
                  <thead>
                    <tr>
                      <th scope="col">{tr.members.email}</th>
                      <th scope="col">{tr.members.role}</th>
                      <th scope="col">{tr.members.expires}</th>
                      <th scope="col">{tr.members.actions}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {loaded.invitations.map(({ id, email, role, expires_at }) => (
                      <tr key={id}>
                        <th scope="row">{email}</th>
                        <td>{tr.role[role]}</td>
                        <td>
                          <time dateTime={expires_at}>{timestamp(expires_at)}</time>
                        </td>
                        <td>
                          <button
                            type="button"
                            aria-label={tr.members.revokeOf(email)}
                            disabled={busy}
                            onClick={() =>
                              void act(failureMessage(null), async () => {
                                await api.revokeInvitation(id, csrf);
                                return tr.members.revoked(email);
                              })
                            }
                          >
                            {tr.members.revoke}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </>
  );
}

/** Belirteç `#` sonrasında: sunucuya ve günlüklere gitmez. */
function oneTimeLink(label: string, page: "davet" | "parola", token: string): OneTimeLink {
  return { label, url: `${window.location.origin}/${page}#${token}` };
}

function LinkBox({ label, url }: OneTimeLink) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [copied, setCopied] = useState(false);

  async function copy() {
    input.current?.select();
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      // Pano izni yoksa bağlantı seçili kalır; kişi kendisi kopyalar.
    }
  }

  return (
    <div className="link" role="status">
      <label htmlFor={id}>{label}</label>
      <p>{tr.members.linkHint}</p>
      <span>
        <input id={id} ref={input} value={url} readOnly onFocus={(event) => event.target.select()} />
        <button type="button" onClick={() => void copy()}>
          {copied ? tr.members.copied : tr.members.copy}
        </button>
      </span>
    </div>
  );
}

interface MemberRowProps {
  member: Member;
  self: boolean;
  editable: boolean;
  roles: Role[];
  busy: boolean;
  onRole: (role: Role) => void;
  onReset: () => void;
  onClose: () => void;
  onRemove: () => void;
}

function MemberRow(props: MemberRowProps) {
  const { member, self, editable, roles, busy, onRole, onReset, onClose, onRemove } = props;
  const { email } = member;
  const [role, setRole] = useState(member.role);
  const open = editable && !self;
  return (
    <tr>
      <th scope="row">{email}</th>
      <td>
        {open ? (
          <span className="actions">
            <select
              aria-label={tr.members.roleOf(email)}
              value={role}
              disabled={busy}
              onChange={(event) => setRole(event.target.value as Role)}
            >
              {roles.map((value) => (
                <option key={value} value={value}>
                  {tr.role[value]}
                </option>
              ))}
            </select>
            {role !== member.role && (
              <button
                type="button"
                className="primary"
                aria-label={tr.members.saveRoleOf(email)}
                disabled={busy}
                onClick={() => onRole(role)}
              >
                {tr.members.saveRole}
              </button>
            )}
          </span>
        ) : (
          tr.role[member.role]
        )}
      </td>
      <td>
        <time dateTime={member.created_at}>{timestamp(member.created_at)}</time>
      </td>
      <td>
        {self && tr.members.you}
        {open && (
          <span className="actions">
            <button
              type="button"
              aria-label={tr.members.resetOf(email)}
              disabled={busy}
              onClick={onReset}
            >
              {tr.members.reset}
            </button>
            <button
              type="button"
              aria-label={tr.members.closeOf(email)}
              disabled={busy}
              onClick={onClose}
            >
              {tr.members.close}
            </button>
            <button
              type="button"
              className="danger"
              aria-label={tr.members.removeOf(email)}
              disabled={busy}
              onClick={onRemove}
            >
              {tr.members.remove}
            </button>
          </span>
        )}
      </td>
    </tr>
  );
}

interface InviteFormProps {
  roles: Role[];
  busy: boolean;
  onInvite: (email: string, role: Role) => Promise<boolean>;
}

function InviteForm({ roles, busy, onInvite }: InviteFormProps) {
  const id = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    if (await onInvite(String(values.get("email")).trim(), values.get("role") as Role)) form.reset();
  }

  return (
    <form className="settings" onSubmit={submit} method="post">
      <label htmlFor={`${id}-email`}>{tr.members.email}</label>
      <input
        id={`${id}-email`}
        name="email"
        type="email"
        autoComplete="off"
        required
        maxLength={254}
      />
      <label htmlFor={`${id}-role`}>{tr.members.role}</label>
      <select id={`${id}-role`} name="role" defaultValue="reviewer">
        {roles.map((role) => (
          <option key={role} value={role}>
            {tr.role[role]}
          </option>
        ))}
      </select>
      <button type="submit" className="primary" disabled={busy}>
        {tr.members.createLink}
      </button>
    </form>
  );
}
