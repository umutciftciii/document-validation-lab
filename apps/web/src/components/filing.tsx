"use client";

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api } from "@/lib/api";
import type { Flow, SchemaVersion } from "@/lib/contract";
import { learnLabels } from "@/messages/schema-labels";

import { handleSignedOut } from "./session";

interface Filing {
  /** Yüklenene kadar boş; gelmezse liste süzülmeden çalışır, hatayı yükleme paneli gösterir. */
  flows: Flow[];
  /** Yayımlanmış şema sürümleri; gelmezse alan adları şemadaki hâliyle görünür. */
  schemas: SchemaVersion[];
  /** Listeyi süzen dosya; boşsa bütün belgeler. */
  flowId: string | null;
  choose: (flowId: string | null) => void;
  /** Açık belgenin dosyası. */
  openFlowId: string | null;
  open: (flowId: string | null) => void;
  reload: () => void;
}

const nothing = () => undefined;
const FilingContext = createContext<Filing>({
  flows: [],
  schemas: [],
  flowId: null,
  choose: nothing,
  openFlowId: null,
  open: nothing,
  reload: nothing,
});

export function useFiling(): Filing {
  return useContext(FilingContext);
}

const TONES = 5;

/** Her dosya rengini listedeki yerinden alır; renk tek bilgi değildir, adı hep yanındadır. */
export function toneOf(flows: Flow[], flowId: string | null): string {
  const position = flows.findIndex(({ id }) => id === flowId);
  return position < 0 ? "tone-all" : `tone-${position % TONES}`;
}

export function FilingProvider({ children }: { children: ReactNode }) {
  const [flows, setFlows] = useState<Flow[]>([]);
  const [schemas, setSchemas] = useState<SchemaVersion[]>([]);
  const [flowId, choose] = useState<string | null>(null);
  const [openFlowId, open] = useState<string | null>(null);
  const [round, setRound] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.flows(controller.signal).then(
      ({ items }) => {
        // Yeni Flow listenin başına gelir; eskiler rengini korusun diye eskiden yeniye dizilir.
        const active = items.filter(({ status }) => status === "active").reverse();
        setFlows(active);
        choose((id) => (active.some((flow) => flow.id === id) ? id : null));
      },
      (error: unknown) => {
        if (!controller.signal.aborted) handleSignedOut(error);
      },
    );
    api.schemas(controller.signal).then(
      (items) => {
        learnLabels(items);
        setSchemas(items);
      },
      (error: unknown) => {
        if (!controller.signal.aborted) handleSignedOut(error);
      },
    );
    return () => controller.abort();
  }, [round]);

  const value = useMemo(
    () => ({
      flows,
      schemas,
      flowId,
      choose,
      openFlowId,
      open,
      reload: () => setRound((n) => n + 1),
    }),
    [flows, schemas, flowId, openFlowId],
  );
  return <FilingContext.Provider value={value}>{children}</FilingContext.Provider>;
}
