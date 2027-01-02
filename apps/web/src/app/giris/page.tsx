import type { Metadata } from "next";

import { LoginForm } from "@/components/login-form";
import { Welcome } from "@/components/welcome";
import { safeReturnPath } from "@/lib/navigation";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.actions.signIn} · ${tr.product}` };

export default async function LoginPage({ searchParams }: PageProps<"/giris">) {
  const { donus } = await searchParams;
  return (
    <Welcome title={tr.login.title}>
      <LoginForm returnTo={safeReturnPath(donus)} />
    </Welcome>
  );
}
