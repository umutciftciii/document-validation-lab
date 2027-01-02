import type { Metadata } from "next";

import { TokenForm } from "@/components/token-form";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.link.reset} · ${tr.product}` };

export default function PasswordPage() {
  return (
    <main className="login">
      <h1>{tr.link.reset}</h1>
      <TokenForm kind="reset" />
    </main>
  );
}
