import { ThreadId } from "@nabla-engine/contracts";
import { expect, it } from "vite-plus/test";

import { nablaPanelSurface, nablaPanelTitle, readNablaPanelSurface } from "./panelViews";

const one = ThreadId.make("agent-1");

it("keeps a thread's agents in one tab, and gives every run its own", () => {
  const all = nablaPanelSurface({ kind: "agents", threadId: null });
  expect(nablaPanelSurface({ kind: "agents", threadId: one }).id).toBe(all.id);
  const run = (runId: string) =>
    nablaPanelSurface({ kind: "run", runId, title: "Bug fix", step: null }).id;
  expect(run("a")).not.toBe(run("b"));
});

it("names a tab by what it shows", () => {
  expect(nablaPanelTitle({ kind: "agents", threadId: one })).toBe("Agents");
  expect(nablaPanelTitle({ kind: "run", runId: "a", title: "Bug fix", step: null })).toBe(
    "Bug fix",
  );
});

it("reads back what it saved, and nothing else", () => {
  for (const view of [
    { kind: "agents", threadId: null },
    { kind: "agents", threadId: one },
    { kind: "run", runId: "a", title: "Bug fix", step: null },
    { kind: "run", runId: "a", title: "Bug fix", step: "review" },
  ] as const) {
    const surface = nablaPanelSurface(view);
    expect(readNablaPanelSurface(JSON.parse(JSON.stringify(surface)))).toEqual(surface);
  }
  expect(readNablaPanelSurface({ view: { kind: "run", runId: "a" } })?.view).toMatchObject({
    title: "Team run",
    step: null,
  });
  for (const saved of [
    null,
    {},
    { view: null },
    { view: { kind: "run" } },
    { view: { kind: "x" } },
  ])
    expect(readNablaPanelSurface(saved)).toBeNull();
});
