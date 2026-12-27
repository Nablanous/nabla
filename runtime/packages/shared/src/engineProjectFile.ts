import * as Exit from "effect/Exit";
import * as Schema from "effect/Schema";

import { EngineProjectFile } from "@nabla-engine/contracts";

import { fromLenientJson } from "./schemaJson.ts";

export const EngineProjectFileFromJson = fromLenientJson(EngineProjectFile);

const decodeEngineProjectFile = Schema.decodeExit(EngineProjectFileFromJson);

export function parseEngineProjectFile(contents: string): EngineProjectFile | null {
  const decoded = decodeEngineProjectFile(contents);
  return Exit.isSuccess(decoded) ? decoded.value : null;
}
