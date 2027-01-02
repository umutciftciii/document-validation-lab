import type { Metadata } from "next";

import { Members } from "@/components/members";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.members.title} · ${tr.product}` };

export default function MembersPage() {
  return (
    <main className="content">
      <h1>{tr.members.title}</h1>
      <Members />
    </main>
  );
}
