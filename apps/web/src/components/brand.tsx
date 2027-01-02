import Link from "next/link";

import { tr } from "@/messages/tr";

export function Brand() {
  return (
    <Link href="/" className="brand">
      <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true">
        <path d="M2 1h13l7 7v15H2z" className="sheet" />
        <path d="M15 1v7h7zM7 12h10v5H7z" className="mark" />
      </svg>
      {tr.product}
    </Link>
  );
}
