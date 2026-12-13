import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

/** Collects changes for a moment, so that a busy desk does not cause constant reloading. */
const BATCH_MS = 500;

/**
 * Refetches tickets on screen when anyone changes them, and notifications when there are new ones.
 *
 * Connected only while the tab is visible. Browsers allow about six connections per site over
 * HTTP/1.1, so a connection in every background tab would block all other requests.
 */
export function useLiveUpdates(enabled: boolean) {
  const client = useQueryClient();

  useEffect(() => {
    if (!enabled) return;
    let source: EventSource | undefined;
    let timer: number | undefined;
    let changed = new Set<string>();

    const refetch = () => {
      timer = undefined;
      const keys = changed;
      changed = new Set();
      void client.invalidateQueries({ queryKey: ["tickets"] });
      for (const key of keys) void client.invalidateQueries({ queryKey: ["ticket", key] });
    };

    const connect = () => {
      if (source || document.hidden) return;
      source = new EventSource("/api/v1/events");
      // Events are lost while disconnected, so every (re)connection starts with a refetch.
      source.onopen = () => {
        void client.invalidateQueries({ queryKey: ["tickets"] });
        void client.invalidateQueries({ queryKey: ["ticket"] });
        void client.invalidateQueries({ queryKey: ["notifications"] });
      };
      source.onmessage = (message: MessageEvent<string>) => {
        const event = JSON.parse(message.data) as { kind: string; key: string };
        if (event.kind === "notification") {
          void client.invalidateQueries({ queryKey: ["notifications"] });
        }
        if (event.kind !== "ticket") return;
        changed.add(event.key);
        timer ??= window.setTimeout(refetch, BATCH_MS);
      };
      source.onerror = () => {
        // After an error response, such as 502 during an update, browsers do not try again.
        if (source?.readyState !== EventSource.CLOSED) return;
        disconnect();
        retry = window.setTimeout(connect, 5_000);
      };
    };

    let retry: number | undefined;
    const disconnect = () => {
      window.clearTimeout(retry);
      source?.close();
      source = undefined;
    };

    const onVisibilityChange = () => (document.hidden ? disconnect() : connect());

    connect();
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.clearTimeout(timer);
      disconnect();
    };
  }, [client, enabled]);
}
