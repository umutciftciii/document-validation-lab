import type { Metadata } from "next";

import { DocumentView } from "@/components/document-view";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.documents.name} · ${tr.product}` };

export default async function DocumentPage({ params }: PageProps<"/belgeler/[id]">) {
  const { id } = await params;
  return <DocumentView id={id} />;
}
