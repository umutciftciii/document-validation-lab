import type { ReactNode } from "react";

import { tr } from "@/messages/tr";

import { Brand } from "./brand";

/** Oturum açmadan görülen sayfalar: giriş, davet ve parola bağlantısı. */
export function Welcome({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="welcome">
      <div className="poster">
        <Brand />
        <p>{tr.login.slogan}</p>
        <svg viewBox="0 0 640 500" aria-hidden="true">
          <path className="blue" d="M60 100h190l34 42h296v400H60z" />
          <g transform="rotate(-5 300 190)">
            <path className="paper" d="M150 10h250l60 60v300H150z" />
            <path className="fold" d="M400 10v60h60z" />
            <path className="ink" d="M186 54h130v22H186z" />
            <path className="line" d="M186 106h230v13H186z" />
            <path className="yellow" d="M186 136h120v24H186z" />
            <path className="pale" d="M330 136h96v24h-96z" />
          </g>
          <path className="yellow" d="M40 182h200l34 40h326v320H40z" />
          <path className="coral" d="M20 280h210l34 42h356v220H20z" />
          <rect className="ink" x="56" y="370" width="220" height="30" rx="6" />
          <rect className="pale" x="56" y="416" width="140" height="18" rx="5" />
        </svg>
      </div>
      <main className="login">
        <h1>{title}</h1>
        {children}
      </main>
    </div>
  );
}
