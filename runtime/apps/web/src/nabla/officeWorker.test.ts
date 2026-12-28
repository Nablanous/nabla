import { expect, it, vi } from "vite-plus/test";

import { serveWorker, type Method } from "../components/files/office/worker-rpc";

it("only dispatches methods registered by the office worker", async () => {
  const worker = new EventTarget();
  const replies: unknown[] = [];
  const finished = new Promise<void>((resolve) => {
    vi.stubGlobal(
      "self",
      Object.assign(worker, {
        postMessage(reply: unknown) {
          replies.push(reply);
          if (replies.length === 3) resolve();
        },
      }),
    );
  });
  try {
    serveWorker<{ echo: Method<string, string> }>({ echo: (text) => text });
    for (const [id, method] of ["constructor", "toString", "echo"].entries()) {
      worker.dispatchEvent(new MessageEvent("message", { data: { id, method, input: "hello" } }));
    }
    await finished;
    expect(replies).toMatchObject([
      { id: 0, ok: false, message: "Unknown method constructor" },
      { id: 1, ok: false, message: "Unknown method toString" },
      { id: 2, ok: true, value: "hello" },
    ]);
  } finally {
    vi.unstubAllGlobals();
  }
});
