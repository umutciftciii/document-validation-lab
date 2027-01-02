import type { Metadata } from "next";

import { ApiKeys } from "@/components/api-keys";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.apiKeys.title} · ${tr.product}` };

export default function ApiKeysPage() {
  return (
    <main className="content">
      <h1>{tr.apiKeys.title}</h1>
      <ApiKeys />
    </main>
  );
}
