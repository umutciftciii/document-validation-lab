import type { Metadata } from "next";

import { TokenForm } from "@/components/token-form";
import { Welcome } from "@/components/welcome";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.link.reset} · ${tr.product}` };

export default function PasswordPage() {
  return (
    <Welcome title={tr.link.reset}>
      <TokenForm kind="reset" />
    </Welcome>
  );
}
