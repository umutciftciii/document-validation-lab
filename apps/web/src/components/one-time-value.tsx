"use client";

import { useId, useRef, useState } from "react";

import { tr } from "@/messages/tr";

export interface OneTime {
  label: string;
  hint: string;
  value: string;
}

/** Yalnızca oluşturma yanıtında görünen değer: kopyalanır, sayfadan çıkınca kaybolur. */
export function OneTimeValue({ label, hint, value }: OneTime) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [copied, setCopied] = useState(false);

  async function copy() {
    input.current?.select();
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
    } catch {
      // Pano izni yoksa değer seçili kalır; kişi kendisi kopyalar.
    }
  }

  return (
    <div className="link" role="status">
      <label htmlFor={id}>{label}</label>
      <p>{hint}</p>
      <span>
        <input id={id} ref={input} value={value} readOnly onFocus={(event) => event.target.select()} />
        <button type="button" onClick={() => void copy()}>
          {copied ? tr.actions.copied : tr.actions.copy}
        </button>
      </span>
    </div>
  );
}
