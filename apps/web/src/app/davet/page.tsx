import type { Metadata } from "next";

import { TokenForm } from "@/components/token-form";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.link.invitation} · ${tr.product}` };

export default function InvitationPage() {
  return (
    <main className="login">
      <h1>{tr.link.invitation}</h1>
      <TokenForm kind="invitation" />
    </main>
  );
}
