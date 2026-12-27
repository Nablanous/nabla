import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ProjectId } from "@nabla-engine/contracts";

import {
  type PendingReviewComment,
  pullRequestReviewKey,
  usePullRequestReviewStore,
} from "./pullRequestReviewStore";

function comment(id: string, body = id): PendingReviewComment {
  return { id, body, path: "src/app.ts", position: { kind: "added", newLine: 1 } };
}

/** Windows of one browser. A write reaches the other windows only when its event is delivered. */
function openBrowser() {
  const items = new Map<string, string>();
  const windows: EventTarget[] = [];
  const events: Array<() => void> = [];
  const browser = {
    storageIsFull: false,
    async openWindow() {
      const opened = new EventTarget();
      windows.push(opened);
      const announce = (key: string) =>
        events.push(() => {
          for (const other of windows) {
            if (other === opened) continue;
            other.dispatchEvent(Object.assign(new Event("storage"), { key }));
          }
        });
      vi.stubGlobal("window", opened);
      vi.stubGlobal("localStorage", {
        get length() {
          return items.size;
        },
        key: (index: number) => [...items.keys()][index] ?? null,
        getItem: (key: string) => items.get(key) ?? null,
        setItem: (key: string, value: string) => {
          if (browser.storageIsFull) {
            throw new DOMException("The quota has been exceeded.", "QuotaExceededError");
          }
          if (items.get(key) === value) return;
          items.set(key, value);
          announce(key);
        },
        removeItem: (key: string) => {
          if (items.delete(key)) announce(key);
        },
      });
      vi.resetModules();
      return (await import("./pullRequestReviewStore")).usePullRequestReviewStore;
    },
    deliverEvents() {
      for (let event = events.shift(); event; event = events.shift()) event();
    },
  };
  return browser;
}

describe("pull request review drafts", () => {
  beforeEach(() => {
    usePullRequestReviewStore.setState({ drafts: {}, summaries: {} });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("restores pending line comments and the review summary in a fresh module", async () => {
    const browser = openBrowser();
    const first = await browser.openWindow();
    const key = pullRequestReviewKey({
      projectId: ProjectId.make("repro-project"),
      repository: "example/repo",
      number: 1,
    });
    const draft = comment("line-1", "Keep this line comment");
    first.getState().addComment(key, draft);
    first.getState().setSummary(key, "Keep this summary");
    expect(first.getState().drafts[key]).toEqual([draft]);

    const { drafts, summaries } = (await browser.openWindow()).getState();
    expect({ comments: drafts[key], summary: summaries[key] }).toEqual({
      comments: [draft],
      summary: "Keep this summary",
    });
  });

  it("keeps the review in memory while browser storage is full", async () => {
    const browser = openBrowser();
    const store = await browser.openWindow();
    browser.storageIsFull = true;
    store.getState().addComment("review-a", comment("submitted"));
    store.getState().addComment("review-a", comment("kept"));
    store.getState().setSummary("review-a", "Keep this summary");
    store.getState().removeComments("review-a", ["submitted"]);
    const kept = {
      drafts: { "review-a": [comment("kept")] },
      summaries: { "review-a": "Keep this summary" },
    };
    expect(store.getState()).toMatchObject(kept);

    browser.storageIsFull = false;
    store.getState().addComment("review-b", comment("later"));
    expect((await browser.openWindow()).getState()).toMatchObject(kept);
  });

  it("drops a comment that another window submitted", async () => {
    const browser = openBrowser();
    const first = await browser.openWindow();
    first.getState().addComment("review-a", comment("submitted"));
    const second = await browser.openWindow();
    expect(second.getState().drafts["review-a"]).toEqual([comment("submitted")]);

    first.getState().removeComments("review-a", ["submitted"]);
    second.getState().addComment("review-b", comment("unrelated"));
    browser.deliverEvents();
    for (const store of [first, second, await browser.openWindow()]) {
      expect(store.getState().drafts).toEqual({ "review-b": [comment("unrelated")] });
    }
  });

  it("keeps what two windows write before either hears from the other", async () => {
    const browser = openBrowser();
    const first = await browser.openWindow();
    const second = await browser.openWindow();
    first.getState().addComment("review-a", comment("1-first-window"));
    first.getState().setSummary("review-a", "Summary of A");
    second.getState().addComment("review-a", comment("2-second-window"));
    second.getState().addComment("review-b", comment("3-other-review"));
    second.getState().setSummary("review-b", "Summary of B");
    browser.deliverEvents();

    for (const store of [first, second, await browser.openWindow()]) {
      const { drafts, summaries } = store.getState();
      expect(summaries).toEqual({ "review-a": "Summary of A", "review-b": "Summary of B" });
      expect(drafts["review-a"]).toHaveLength(2);
      expect(drafts["review-a"]).toEqual(
        expect.arrayContaining([comment("1-first-window"), comment("2-second-window")]),
      );
      expect(drafts["review-b"]).toEqual([comment("3-other-review")]);
    }
  });

  it("keeps both summaries when two windows write one for the same review", async () => {
    const browser = openBrowser();
    const first = await browser.openWindow();
    const second = await browser.openWindow();
    first.getState().setSummary("review-a", "Typed in the first window");
    second.getState().setSummary("review-a", "Typed in the second window");
    browser.deliverEvents();

    for (const store of [first, second, await browser.openWindow()]) {
      expect(store.getState().summaries["review-a"]).toBe(
        "Typed in the first window\n\nTyped in the second window",
      );
    }
  });

  it("removes only the line comments included in a submitted snapshot", () => {
    const store = usePullRequestReviewStore.getState();
    store.addComment("review-a", comment("submitted"));
    const submittedIds =
      usePullRequestReviewStore.getState().drafts["review-a"]?.map((entry) => entry.id) ?? [];

    usePullRequestReviewStore.getState().addComment("review-a", comment("added-in-flight"));
    usePullRequestReviewStore.getState().removeComments("review-a", submittedIds);

    expect(usePullRequestReviewStore.getState().drafts["review-a"]).toEqual([
      comment("added-in-flight"),
    ]);
  });

  it("keeps drafts on different hosts separate when a thread reviews the same repository and number", () => {
    const reference = {
      projectId: ProjectId.make("project-a"),
      repository: "owner/repo",
      number: 7,
    };
    const publicKey = pullRequestReviewKey({ ...reference, host: "github.com" });
    const enterpriseKey = pullRequestReviewKey({ ...reference, host: "github.example.com" });
    const store = usePullRequestReviewStore.getState();
    store.addComment(publicKey, comment("public"));
    store.setSummary(publicKey, "Public review");

    expect(usePullRequestReviewStore.getState().drafts[enterpriseKey]).toBeUndefined();
    expect(usePullRequestReviewStore.getState().summaries[enterpriseKey]).toBeUndefined();

    store.addComment(enterpriseKey, comment("enterprise"));
    store.setSummary(enterpriseKey, "Enterprise review");
    store.clear(enterpriseKey);
    store.clearSummary(enterpriseKey, "Enterprise review");

    expect(usePullRequestReviewStore.getState().drafts[publicKey]).toEqual([comment("public")]);
    expect(usePullRequestReviewStore.getState().summaries[publicKey]).toBe("Public review");
  });

  it("does not clear a summary revised while submission is in flight", () => {
    const store = usePullRequestReviewStore.getState();
    store.setSummary("review-a", "Submitted body");
    usePullRequestReviewStore.getState().setSummary("review-a", "Revised body");
    usePullRequestReviewStore.getState().clearSummary("review-a", "Submitted body");

    expect(usePullRequestReviewStore.getState().summaries["review-a"]).toBe("Revised body");
  });
});
