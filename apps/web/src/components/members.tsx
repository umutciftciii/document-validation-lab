"use client";

import { useId, useState, type FormEvent } from "react";

import { api } from "@/lib/api";
import type { Invitation, Member, Role } from "@/lib/contract";
import { timestamp } from "@/lib/format";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { OneTimeValue, type OneTime } from "./one-time-value";
import { useSession } from "./session";
import { useManaged } from "./use-managed";

interface Loaded {
  members: Member[];
  invitations: Invitation[];
}

const load = async (signal: AbortSignal): Promise<Loaded> => {
  const [members, invitations] = await Promise.all([api.members(signal), api.invitations(signal)]);
  return { members, invitations };
};

const ROLES = Object.keys(tr.role) as Role[];

export function Members() {
  const session = useSession();
  const manager = session.role === "owner" || session.role === "admin";
  /** Sahip rolünü yalnızca sahip verir. */
  const grantable = ROLES.filter((role) => role !== "owner" || session.role === "owner");
  const { loaded, failure, message, secret, busy, act, retry } = useManaged(load, {
    allowed: manager,
    messages: { 404: tr.members.gone, 422: tr.members.invalid },
  });
  const [removing, setRemoving] = useState<Member | null>(null);
  const [resetting, setResetting] = useState<Member | null>(null);
  const [revokeKeys, setRevokeKeys] = useState(true);
  const keysId = useId();

  if (!manager) return <p>{tr.members.readOnly}</p>;
  const csrf = session.csrf_token;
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
        {resetting !== null && (
          <div
            className="confirm"
            role="group"
            aria-label={tr.members.resetTwoStepOf(resetting.email)}
          >
            <p>{tr.members.resetTwoStepWarning(resetting.email)}</p>
            <button type="button" disabled={busy} autoFocus onClick={() => setResetting(null)}>
              {tr.members.cancel}
            </button>
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  await api.resetTotp(resetting.id, csrf);
                  return tr.members.twoStepReset(resetting.email);
                }, tr.members.twoStepShared).then(() => setResetting(null))
              }
            >
              {tr.members.resetTwoStep}
            </button>
          </div>
        )}
        {removing !== null && (
          <div className="confirm" role="group" aria-label={tr.members.removeOf(removing.email)}>
            <p>{tr.members.removeWarning(removing.email)}</p>
            {removing.api_keys.length > 0 && (
              <>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={revokeKeys}
                    disabled={busy}
                    aria-describedby={keysId}
                    onChange={(event) => setRevokeKeys(event.target.checked)}
                  />
                  {tr.members.revokeKeys(removing.api_keys.length)}
                </label>
                <p id={keysId}>{tr.members.revokeKeysHint(removing.api_keys.join(", "))}</p>
              </>
            )}
            <button type="button" disabled={busy} autoFocus onClick={() => setRemoving(null)}>
              {tr.members.cancel}
            </button>
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  await api.removeMember(removing.id, !revokeKeys, csrf);
                  return tr.members.removed(removing.email);
                }, tr.members.lastOwner).then(() => setRemoving(null))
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
                    busy={busy || removing !== null || resetting !== null}
                    onRole={(role) =>
                      void act(async () => {
                        await api.changeRole(member.id, role, csrf);
                        return tr.members.roleSaved(member.email);
                      }, tr.members.lastOwner)
                    }
                    onReset={() =>
                      void act(async () => {
                        const { token } = await api.createPasswordReset(member.id, csrf);
                        return oneTimeLink(tr.members.resetLink(member.email), "parola", token);
                      }, tr.members.shared)
                    }
                    onClose={() =>
                      void act(async () => {
                        await api.closeSessions(member.id, csrf);
                        return tr.members.closed(member.email);
                      })
                    }
                    onResetTwoStep={() => setResetting(member)}
                    onRemove={() => {
                      setRevokeKeys(true);
                      setRemoving(member);
                    }}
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
                act(async () => {
                  const { invitation, token } = await api.invite({ email, role }, csrf);
                  return oneTimeLink(tr.members.invitationLink(invitation.email), "davet", token);
                }, tr.members.notInvited)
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
                              void act(async () => {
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
function oneTimeLink(label: string, page: "davet" | "parola", token: string): OneTime {
  return { label, hint: tr.members.linkHint, value: `${window.location.origin}/${page}#${token}` };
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
  onResetTwoStep: () => void;
  onRemove: () => void;
}

function MemberRow(props: MemberRowProps) {
  const { member, self, editable, roles, busy, onRole, onReset, onClose } = props;
  const { onResetTwoStep, onRemove } = props;
  const { email } = member;
  const [role, setRole] = useState(member.role);
  const open = editable && !self;
  return (
    <tr>
      <th scope="row">
        {email}
        {member.totp_enabled && <small>{tr.members.twoStep}</small>}
      </th>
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
            {member.totp_enabled && (
              <button
                type="button"
                aria-label={tr.members.resetTwoStepOf(email)}
                disabled={busy}
                onClick={onResetTwoStep}
              >
                {tr.members.resetTwoStep}
              </button>
            )}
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
