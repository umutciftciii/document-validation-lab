import type { Metadata } from "next";

import { Account } from "@/components/account";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.account.title} · ${tr.product}` };

export default function AccountPage() {
  return (
    <main className="content">
      <h1>{tr.account.title}</h1>
      <Account />
    </main>
  );
}
