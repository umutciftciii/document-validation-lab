"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";

import { api, failureMessage } from "@/lib/api";
import type { Role } from "@/lib/contract";
import { goTo } from "@/lib/navigation";
import { tr } from "@/messages/tr";

import { Brand } from "./brand";
import { toneOf, useFiling } from "./filing";
import { handleSignedOut, useSession } from "./session";

const MANAGERS: Role[] = ["owner", "admin"];
/** Ayar bölümleri ve kimin gördüğü; asıl denetim API'dedir. */
const SECTIONS: { href: string; title: string; roles?: Role[] }[] = [
  { href: "/ayarlar", title: tr.settings.section },
  { href: "/uyeler", title: tr.members.title, roles: MANAGERS },
  { href: "/api-anahtarlari", title: tr.apiKeys.title, roles: MANAGERS },
  { href: "/webhooklar", title: tr.webhooks.title, roles: [...MANAGERS, "developer"] },
  { href: "/hesap", title: tr.account.title },
];

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const session = useSession();
  const { flows, flowId, choose, openFlowId } = useFiling();
  const settings = SECTIONS.some(({ href }) => href === path);
  const types = path === "/turler";
  const inDocument = path.startsWith("/belgeler/");
  const current = inDocument ? openFlowId : flowId;
  const tone = settings || types ? "tone-plain" : toneOf(flows, current);

  return (
    <div className={`shell ${tone}`}>
      <header className="cabinet">
        <Brand />
        <nav className="menu" aria-label={tr.shell.menu}>
          <Link href="/" aria-current={settings || types ? undefined : "page"} onClick={() => choose(null)}>
            {tr.documents.title}
          </Link>
          <Link href="/turler" aria-current={types ? "page" : undefined}>
            {tr.types.menu}
          </Link>
          <Link href="/ayarlar" aria-current={settings ? "page" : undefined}>
            {tr.settings.title}
          </Link>
        </nav>
        {settings ? (
          <nav className="tabs" aria-label={tr.shell.sections}>
            {SECTIONS.filter(({ roles }) => roles?.includes(session.role) ?? true).map(
              ({ href, title }, index) => (
                <Link
                  key={href}
                  href={href}
                  className={href === path ? "tab tone-plain" : `tab tone-${index}`}
                  aria-current={href === path ? "page" : undefined}
                >
                  {title}
                </Link>
              ),
            )}
          </nav>
        ) : (
          <nav className="tabs" aria-label={tr.shell.folders}>
            {[{ id: null, name: tr.documents.everything }, ...flows].map(({ id, name }) => (
              <Link
                key={id ?? ""}
                href="/"
                className={`tab ${toneOf(flows, id)}`}
                aria-current={id === current && !types ? "true" : undefined}
                onClick={() => choose(id)}
              >
                {name}
              </Link>
            ))}
          </nav>
        )}
        <SignedIn />
      </header>
      <div className="folder">{children}</div>
    </div>
  );
}

function SignedIn() {
  const session = useSession();
  const [failure, setFailure] = useState<string | null>(null);

  async function signOut() {
    try {
      await api.logout(session.csrf_token);
      goTo("/giris");
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(failureMessage(error));
    }
  }

  return (
    <div className="signed-in">
      <strong className="tenant">{session.tenant.name}</strong>
      <span className="user">
        {session.user.email} · {tr.role[session.role]}
      </span>
      {failure !== null && <span role="alert">{failure}</span>}
      <button type="button" className="quiet" onClick={signOut}>
        {tr.actions.signOut}
      </button>
    </div>
  );
}
