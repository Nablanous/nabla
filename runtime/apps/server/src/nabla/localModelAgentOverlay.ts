import type { NablaOverlay, NablaOverlayTool } from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";

import { LOCAL_MODEL_REASONS } from "../provider/Drivers/LocalModelFailure.ts";

/**
 * Why an agent cannot run as Nabla sent it, or undefined when it can. A part its model cannot use
 * stops the start instead of going missing (interface 9).
 */
export function localModelOverlayRefusal(
  overlay: NablaOverlay,
  chat: { readonly supportsTools: boolean; readonly nablaTools: boolean },
): string | undefined {
  if (Object.keys(overlay.mcpServers).length > 0) return LOCAL_MODEL_REASONS.connectedApps;
  if (!overlay.tools?.length) return undefined;
  if (!chat.supportsTools) return LOCAL_MODEL_REASONS.toolsUnsupported;
  return chat.nablaTools ? undefined : LOCAL_MODEL_REASONS.toolsNotReady;
}

/** What an agent's model reads first: its instructions, then where its file tools work. */
export function localModelAgentPrompt(
  overlay: NablaOverlay,
  workspace: { readonly folder: string; readonly planMode: boolean } | undefined,
): ReadonlyArray<string> {
  if (workspace === undefined) return [overlay.instructions];
  const place = `Your file tools work in the folder ${workspace.folder}.`;
  return [
    overlay.instructions,
    workspace.planMode ? `${place} This is Plan mode, so change nothing.` : place,
  ];
}

/** An attached Studio tool as the function its model calls. */
export interface StudioFunction {
  readonly id: string;
  readonly name: string | undefined;
  readonly spec: {
    readonly type: "function";
    readonly function: {
      readonly name: string;
      readonly description: string;
      readonly parameters: NablaOverlayTool["parameters"];
    };
  };
}

/** The attached Studio tools by function name: a tool's id, longer when `taken` has that name. */
export function localModelStudioFunctions(
  tools: ReadonlyArray<NablaOverlayTool>,
  taken: ReadonlySet<string>,
): ReadonlyMap<string, StudioFunction> {
  const functions = new Map<string, StudioFunction>();
  for (const { id, name, description, parameters } of tools) {
    let called = id;
    while (taken.has(called) || functions.has(called)) called += "_";
    functions.set(called, {
      id,
      name,
      spec: { type: "function", function: { name: called, description, parameters } },
    });
  }
  return functions;
}

const isRecord = Schema.is(Schema.Record(Schema.String, Schema.Unknown));

/** The call of an attached Studio tool. A model names a file by its path, and the engine reads it. */
export const studioCallOf = (
  { id, spec }: StudioFunction,
  args: Readonly<Record<string, unknown>>,
) => {
  const { properties } = spec.function.parameters;
  const takesFile = ([name]: readonly [string, string]) => {
    const input = isRecord(properties) ? properties[name] : undefined;
    return isRecord(input) && input.format === "path";
  };
  const given = Object.entries(studioArguments(args));
  const files = given.filter(takesFile);
  return {
    id,
    arguments: Object.fromEntries(given.filter((each) => !takesFile(each))),
    ...(files.length === 0 ? {} : { files: Object.fromEntries(files) }),
  };
};

/** Studio tools take text, so what a model sends as another type goes as its JSON. */
export const studioArguments = (
  args: Readonly<Record<string, unknown>>,
): Readonly<Record<string, string>> =>
  Object.fromEntries(
    Object.entries(args).flatMap(([name, value]) =>
      value === null || value === undefined
        ? []
        : [[name, typeof value === "string" ? value : JSON.stringify(value)]],
    ),
  );
