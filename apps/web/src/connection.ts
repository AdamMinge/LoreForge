import { useEffect, useRef } from "react";

/**
 * Calls `onReconnect` when the browser comes back online or the tab regains focus: the
 * moments when committed server state may have moved on (02-architecture "reconnect").
 */
export function useOnReconnect(onReconnect: () => void): void {
  const ref = useRef(onReconnect);
  ref.current = onReconnect;
  useEffect(() => {
    const handler = () => ref.current();
    window.addEventListener("online", handler);
    window.addEventListener("focus", handler);
    return () => {
      window.removeEventListener("online", handler);
      window.removeEventListener("focus", handler);
    };
  }, []);
}

/**
 * Asks the browser to confirm leaving while `active`: unsent text lives only in memory
 * (no offline queue), so a reload or navigation would discard it.
 */
export function useUnsavedWarning(active: boolean): void {
  useEffect(() => {
    if (!active) return;
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = ""; // older browsers need a value to show the prompt
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [active]);
}
