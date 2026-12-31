import type { ReactNode } from "react";

import { SessionProvider } from "@/components/session";

export default function ApplicationLayout({ children }: { children: ReactNode }) {
  return <SessionProvider>{children}</SessionProvider>;
}
