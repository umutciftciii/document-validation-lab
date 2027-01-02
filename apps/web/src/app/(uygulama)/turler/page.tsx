import type { Metadata } from "next";

import { DocumentTypes } from "@/components/document-types";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.types.title} · ${tr.product}` };

export default function TypesPage() {
  return (
    <main className="content">
      <DocumentTypes />
    </main>
  );
}
