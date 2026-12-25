import { useEffect, useRef, useState } from "react";
import { ApiError, request } from "./api";
import type { LogEntry } from "./types";

/**
 * Follow an execution over Server-Sent Events.
 *
 * This uses fetch rather than EventSource, because EventSource cannot send an Authorization
 * header and a token in the URL would end up in server logs. After a dropped connection it
 * continues from the last event it saw.
 */
export function useExecutionStream(path: string, active: boolean, onEvent: (entry: LogEntry | null) => void) {
  const [connected, setConnected] = useState(false);
  const handler = useRef(onEvent);
  useEffect(() => {
    handler.current = onEvent;
  });

  useEffect(() => {
    if (!active) return;
    const abort = new AbortController();
    let lastId = 0;
    let failures = 0;

    async function follow(): Promise<boolean> {
      const response = await request(path, { signal: abort.signal, headers: { "Last-Event-ID": String(lastId) } });
      if (!response.body) throw new Error("The stream has no body");
      setConnected(true);
      failures = 0;
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return false;
        buffer += value;
        const messages = buffer.split("\n\n");
        buffer = messages.pop() ?? "";
        for (const message of messages) {
          const field = (name: string) =>
            message.split("\n").find((line) => line.startsWith(`${name}: `))?.slice(name.length + 2);
          if (field("event") === "end") {
            handler.current(null);
            return true;
          }
          const data = field("data");
          if (field("event") === "log" && data) {
            const entry: LogEntry = JSON.parse(data);
            lastId = entry.id;
            handler.current(entry);
          }
        }
      }
    }

    async function run() {
      while (!abort.signal.aborted) {
        try {
          if (await follow()) break;
        } catch (error) {
          if (abort.signal.aborted) break;
          if (error instanceof ApiError && [401, 403, 404].includes(error.status)) break;
          failures += 1;
        }
        setConnected(false);
        await new Promise((resolve) => setTimeout(resolve, Math.min(1000 * 2 ** failures, 15_000)));
      }
      setConnected(false);
    }
    void run();
    return () => abort.abort();
  }, [path, active]);

  return connected;
}
