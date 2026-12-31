import type { Metadata } from "next";

import { LoginForm } from "@/components/login-form";
import { safeReturnPath } from "@/lib/navigation";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.actions.signIn} · ${tr.product}` };

export default async function LoginPage({ searchParams }: PageProps<"/giris">) {
  const { donus } = await searchParams;
  return (
    <main className="login">
      <h1>{tr.product}</h1>
      <LoginForm returnTo={safeReturnPath(donus)} />
    </main>
  );
}
