import { useAtomValue } from "@effect/atom-react";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { Atom } from "effect/reactivity";
import { useEffect, useRef } from "react";

import type { ProviderInstanceEntry } from "../providerInstances";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { usePrimaryEnvironmentId } from "../state/environments";
import { useHostSource } from "./builder/useHostSource";
import { type NablaFolderTrust, readNablaHost } from "./native/host";

/** One thing a project's settings start by themselves, in words for the person. */
export interface NablaFolderThing {
  readonly key: string;
  /** The command or address as written; a plugin's name, or the file nobody could read. */
  readonly what: string;
  /** What it is and which file starts it; for a file nobody could read, why. */
  readonly where: string;
  /** The person's answer so far; null when they have not seen it as it is now. */
  readonly trust: boolean | null;
  /** All of it is on the card. An agent that reads a part nobody could show cannot be trusted. */
  readonly known: boolean;
  /** The agents that read it (contract 4.15). */
  readonly agents: ReadonlyArray<string>;
}

interface NablaFolderNow {
  /** The agents that start something here (contract 4.15), each with the person's answer to it. */
  readonly agents: ReadonlyMap<string, "trusted" | "without" | "ask">;
  readonly things: ReadonlyArray<NablaFolderThing>;
}

export interface NablaFolderQuestion {
  readonly environmentId: EnvironmentId;
  readonly folder: string;
  readonly host: NablaFolderTrust;
  readonly picked: ReadonlyArray<ProviderInstanceEntry>;
  /** A picked agent starts something here that has no answer yet. */
  readonly asks: boolean;
  /** The person's answer, as far as it counts for the picked agents; null while a part has none. */
  readonly trusted: boolean | null;
  /** Nabla could show everything that the picked agents read; without one, that some agent reads. */
  readonly canTrust: boolean;
  readonly things: ReadonlyArray<NablaFolderThing>;
  /** The picked agent that has no way to run here without them, by name. */
  readonly bound: string | null;
}

const KINDS: Readonly<Record<string, string>> = {
  hook: "Hook",
  server: "MCP server",
  plugin: "Plugin",
  tool: "Tool",
  helper: "Helper program",
  environment: "Environment",
  provider: "Model address",
  sharing: "Sharing",
  setting: "Setting",
  rules: "Permissions",
};
/** Agents that take whatever the folder holds; Nabla measured no way around it. */
const BOUND: ReadonlySet<string> = new Set(["antigravity", "other"]);

type Raw = { readonly [key: string]: unknown };
const isRecord = (value: unknown): value is Raw =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const text = (value: unknown) => (typeof value === "string" ? value : "");

function readThing(raw: unknown): ReadonlyArray<NablaFolderThing> {
  if (!isRecord(raw) || text(raw.key) === "") return [];
  const kind = text(raw.kind);
  const file = text(raw.file);
  const name = text(raw.name);
  const said = text(raw.what);
  const thing = {
    key: text(raw.key),
    trust: typeof raw.trust === "boolean" ? raw.trust : null,
    known: raw.known === true,
    agents: Array.isArray(raw.agents) ? raw.agents.map(text) : [],
  };
  return kind === "unreadable"
    ? [{ ...thing, what: file || name, where: said }]
    : [{ ...thing, what: said || name, where: `${KINDS[kind] ?? kind} in ${file}` }];
}

/** What Nabla found in a folder, the unanswered first; null while it has not read it, or cannot. */
export function readFolderTrust(input: unknown): NablaFolderNow | null {
  const data = isRecord(input) ? input.data : null;
  if (!isRecord(data) || !isRecord(data.agents) || !Array.isArray(data.things)) return null;
  const things = data.things.flatMap(readThing);
  const answered = (thing: NablaFolderThing) => (thing.trust === null ? 0 : 1);
  return {
    // A word this page does not know asks: the engine starts the agent as if nobody had answered.
    agents: new Map(
      Object.entries(data.agents).flatMap(([agent, state]) =>
        state === "none"
          ? []
          : [[agent, state === "trusted" || state === "without" ? state : "ask"] as const],
      ),
    ),
    things: things.toSorted((one, other) => answered(one) - answered(other)),
  };
}

const NOBODY: ReadonlyArray<ProviderInstanceEntry> = [];
const agentOf = (entry: ProviderInstanceEntry): string => entry.snapshot.folderAgent ?? "";

/** The folder whose answered question the person opened again. */
const reopenedFolderAtom = Atom.make<string | null>(null).pipe(
  Atom.keepAlive,
  Atom.withLabel("nabla:reopened-folder-question"),
);
export const reopenFolderQuestion = (folder: string | null): void =>
  appAtomRegistry.set(reopenedFolderAtom, folder);
export const useReopenedFolder = (): string | null => useAtomValue(reopenedFolderAtom);

/**
 * What agents start by themselves in this folder, and the person's answer to it (Nabla D890). Null
 * where nothing starts, and wherever this page cannot take the answer: another computer's chat, a
 * browser on another device, a page outside Nabla.
 */
export function useFolderQuestion(input: {
  readonly environmentId: EnvironmentId;
  readonly folder: string | null | undefined;
  readonly picked?: ReadonlyArray<ProviderInstanceEntry>;
  /** An agent works here and may be changing these settings, so its end is a time to look again. */
  readonly working?: boolean;
}): NablaFolderQuestion | null {
  const { environmentId, folder, picked = NOBODY, working = false } = input;
  const here = usePrimaryEnvironmentId() === environmentId;
  const host = here ? (readNablaHost()?.folderTrust ?? null) : null;
  const source = folder ? host?.follow(folder) : undefined;
  const now = readFolderTrust(useHostSource(source));
  const refresh = source?.refresh;
  const worked = useRef(false);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- the agent may have changed the project's settings, which only Nabla can look at
  useEffect(() => {
    if (worked.current && !working) void refresh?.();
    worked.current = working;
  }, [refresh, working]);
  // What is there may start nothing: a server's variables without a server.
  if (!folder || host === null || !now?.things.length || now.agents.size === 0) return null;
  const concerned = picked.filter((entry) => now.agents.has(agentOf(entry)));
  const states = concerned.map((entry) => now.agents.get(agentOf(entry)));
  const shown = (agent: string) =>
    now.things.every((thing) => thing.known || !thing.agents.includes(agent));
  const known = now.things.filter((thing) => thing.known);
  return {
    environmentId,
    folder,
    host,
    picked,
    asks: states.includes("ask"),
    trusted: now.things.some((thing) => thing.trust === null)
      ? null
      : states.length > 0
        ? states.every((state) => state === "trusted")
        : known.length > 0 && known.every((thing) => thing.trust),
    canTrust:
      states.length > 0
        ? concerned.every((entry) => shown(agentOf(entry)))
        : [...now.agents.keys()].some(shown),
    things: now.things,
    bound: concerned.find((entry) => BOUND.has(agentOf(entry)))?.displayName ?? null,
  };
}

/** Whether a turn failed because its agent would not start without the project's own programs. */
export const needsTrust = (message: string): boolean =>
  /\btrust (?:this|the) project\b|\btrust it in Nabla\b/iu.test(message);
