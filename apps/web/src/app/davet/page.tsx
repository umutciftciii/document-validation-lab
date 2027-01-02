import type { Metadata } from "next";

import { TokenForm } from "@/components/token-form";
import { Welcome } from "@/components/welcome";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.link.invitation} · ${tr.product}` };

export default function InvitationPage() {
  return (
    <Welcome title={tr.link.invitation}>
      <TokenForm kind="invitation" />
    </Welcome>
  );
}
