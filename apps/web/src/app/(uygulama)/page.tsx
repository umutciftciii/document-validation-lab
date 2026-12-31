import type { Metadata } from "next";

import { DocumentList } from "@/components/document-list";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.documents.title} · ${tr.product}` };

export default function DocumentsPage() {
  return <DocumentList />;
}
