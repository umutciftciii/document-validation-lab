"use client";

import { useId, useState } from "react";

import { tr } from "@/messages/tr";

interface PasswordInputProps {
  label: string;
  name: string;
  hint?: string;
  autoComplete: "current-password" | "new-password";
}

/** İkinci kez yazdırmak yerine gösterme seçeneği: yazım hatasını kişi kendisi görür. */
export function PasswordInput({ label, name, hint, autoComplete }: PasswordInputProps) {
  const id = useId();
  const [visible, setVisible] = useState(false);
  return (
    <>
      <label htmlFor={id}>{label}</label>
      {hint !== undefined && <p id={`${id}-hint`}>{hint}</p>}
      <input
        id={id}
        name={name}
        aria-describedby={hint === undefined ? undefined : `${id}-hint`}
        type={visible ? "text" : "password"}
        autoComplete={autoComplete}
        autoCapitalize="none"
        spellCheck={false}
        required
        maxLength={256}
      />
      <label className="check">
        <input type="checkbox" checked={visible} onChange={() => setVisible(!visible)} />
        {tr.account.show}
      </label>
    </>
  );
}
