import { useEffect } from "react";

import { tr } from "@/messages/tr";

/** Kaydedilmemiş değişiklik varken sekmeyi kapatma ve bağlantıyla ayrılma onay ister. */
export function useLeaveWarning(active: boolean) {
  useEffect(() => {
    if (!active) return;
    function onUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
    }
    function onClick(event: MouseEvent) {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (link === null || link.hasAttribute("download") || window.confirm(tr.review.leave)) return;
      event.preventDefault();
      event.stopPropagation();
    }
    window.addEventListener("beforeunload", onUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("beforeunload", onUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [active]);
}
