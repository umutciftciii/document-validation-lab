import type { Metadata } from "next";

import { SettingsForm } from "@/components/settings-form";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.settings.title} · ${tr.product}` };

export default function SettingsPage() {
  return <SettingsForm />;
}
