import type { Metadata } from "next";

import { FlowSettings } from "@/components/flow-settings";
import { SettingsForm } from "@/components/settings-form";
import { tr } from "@/messages/tr";

export const metadata: Metadata = { title: `${tr.settings.title} · ${tr.product}` };

export default function SettingsPage() {
  return (
    <main className="content">
      <h1>{tr.settings.title}</h1>
      <SettingsForm />
      <FlowSettings />
    </main>
  );
}
