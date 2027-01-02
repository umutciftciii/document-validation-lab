import type { Metadata } from "next";

import { Webhooks } from "@/components/webhooks";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.webhooks.title} · ${tr.product}` };

export default function WebhooksPage() {
  return (
    <main className="content">
      <h1>{tr.webhooks.title}</h1>
      <Webhooks />
    </main>
  );
}
