import type { ReactNode } from "react";

import { FilingProvider } from "@/components/filing";
import { SessionProvider } from "@/components/session";
import { Shell } from "@/components/shell";

export default function ApplicationLayout({ children }: { children: ReactNode }) {
  return (
    <SessionProvider>
      <FilingProvider>
        <Shell>{children}</Shell>
      </FilingProvider>
    </SessionProvider>
  );
}
