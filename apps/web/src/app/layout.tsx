import type { Metadata, Viewport } from "next";
import { connection } from "next/server";
import type { ReactNode } from "react";

import { tr } from "@/messages/tr";

import "@fontsource-variable/rethink-sans";

import "./globals.css";

export const metadata: Metadata = { title: tr.product, robots: { index: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default async function RootLayout({ children }: { children: ReactNode }) {
  await connection(); // nonce her istekte değişir; sayfa derleme sırasında üretilemez
  return (
    <html lang="tr">
      <body>{children}</body>
    </html>
  );
}
