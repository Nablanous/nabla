// @effect-diagnostics nodeBuiltinImport:off -- reads the app's own sources.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

import { NATIVE_SWAPS } from "../../vite/nablaSwaps";

const SRC = NodePath.resolve(import.meta.dirname, "..");
const under = (file: string) => NodePath.relative(SRC, file).replaceAll("\\", "/");

/** The modules a source loads as it loads: its type imports and `import()` are left out. */
function loadedBy(source: string): ReadonlyArray<string> {
  const statement = /^\s*(?:import|export)\s+(?!type\b)(?:([^"';]*?)\sfrom\s+)?"([^"]+)"/gmu;
  return [...source.matchAll(statement)]
    .filter(([, names]) => {
      const list = names?.match(/^\{([^}]*)\}$/u)?.[1]?.split(",") ?? null;
      return list === null || list.some((name) => name.trim() && !name.trim().startsWith("type "));
    })
    .map(([, , module]) => module!);
}

function fileOf(module: string, importer: string): string | null {
  const base = module.startsWith("~/")
    ? NodePath.join(SRC, module.slice(2))
    : module.startsWith(".")
      ? NodePath.resolve(NodePath.dirname(importer), module)
      : null;
  if (base === null) return null;
  const file = ["", ".ts", ".tsx", "/index.ts", "/index.tsx"]
    .map((ending) => base + ending)
    .find((path) => NodeFS.existsSync(path) && NodeFS.statSync(path).isFile());
  if (file === undefined) return null;
  const from = under(importer);
  const swap = NATIVE_SWAPS.find(
    ({ original, replacement, onlyIn, inNablaToo }) =>
      original === under(file) &&
      (onlyIn === undefined || onlyIn.includes(from)) &&
      (inNablaToo ? from !== replacement : !from.startsWith("nabla/")),
  );
  return swap === undefined ? file : NodePath.join(SRC, swap.replacement);
}

/** What the first load of an entry brings along, files under `src/` and packages by name. */
function firstLoad(entry: string): ReadonlyMap<string, string | null> {
  const reached = new Map<string, string | null>([[entry, null]]);
  const waiting = [NodePath.join(SRC, entry)];
  for (let file = waiting.pop(); file !== undefined; file = waiting.pop()) {
    for (const module of loadedBy(NodeFS.readFileSync(file, "utf8"))) {
      const next = fileOf(module, file);
      const name = next === null ? module : under(next);
      if (reached.has(name)) continue;
      reached.set(name, under(file));
      if (next !== null && /\.tsx?$/u.test(next)) waiting.push(next);
    }
  }
  return reached;
}

describe("what the Chat loads before its first picture", () => {
  it("reads imports as the bundler does", () => {
    const source = `
import type { A } from "./types";
import { type B, type C } from "./types-too";
import { type D, real } from "./values";
import Default, { type E } from "./default";
export { again } from "./again";
import {
  one,
  two,
} from "./lines";
import "./effect";
const later = () => import("./later");
`;
    expect(loadedBy(source)).toEqual(["./values", "./default", "./again", "./lines", "./effect"]);
  });

  it("leaves the timeline, Markdown, pickers and dialogs for later", () => {
    const loaded = firstLoad("components/ThreadRouteView.tsx");
    expect(loaded.size).toBeGreaterThan(400);
    for (const part of ["components/ChatView.tsx", "components/BranchToolbar.tsx"]) {
      expect(loaded.has(part), part).toBe(true);
    }
    for (const later of [
      "components/ChatMarkdown.tsx",
      "components/CommandPalette.tsx",
      "components/DiffWorkerPoolProvider.tsx",
      "components/chat/ComposerPendingUserInputPanel.tsx",
      "components/chat/MessagesTimeline.tsx",
      "components/chat/ModelPickerContent.tsx",
      "components/chat/QueuedRunsControl.tsx",
      "components/chat/ShellCommandBlock.tsx",
      "components/chat/ThreadDetailsPanel.tsx",
      "components/files/AttachmentFilePreview.tsx",
      "components/usage/UsageLimits.tsx",
      "@legendapp/list/react",
      "gt-react",
    ]) {
      expect(loaded.get(later), `${later} is loaded by`).toBeUndefined();
    }
  });
});
