import { EnvironmentId } from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";

import { useHostSource } from "./builder/useHostSource";
import { readNablaHost } from "./native/host";

/** Another computer of this person whose Nabla this one can ask (interface 6, Nabla D883). */
export interface NablaComputer {
  readonly environmentId: EnvironmentId;
  readonly name: string;
}

const isEnvironmentId = Schema.is(EnvironmentId);

/** Nabla's list of them, without the rows that name no engine. */
export function readNablaComputers(payload: unknown): ReadonlyArray<NablaComputer> {
  if (!Array.isArray(payload)) return [];
  return payload.flatMap((row: unknown) => {
    if (typeof row !== "object" || row === null) return [];
    const { environmentId, name } = row as { readonly [key: string]: unknown };
    return isEnvironmentId(environmentId) && typeof name === "string" && name.trim() !== ""
      ? [{ environmentId, name: name.trim() }]
      : [];
  });
}

/** The computer an environment runs on, when it is one of those. Null for this computer. */
export function useNablaComputer(environmentId: EnvironmentId | null): NablaComputer | null {
  const listed = readNablaComputers(useHostSource(readNablaHost()?.computers));
  return listed.find((computer) => computer.environmentId === environmentId) ?? null;
}
