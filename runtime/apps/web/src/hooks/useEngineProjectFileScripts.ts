import {
  NABLAENGINE_PROJECT_FILE_NAME,
  type EnvironmentId,
  type EngineProjectFile,
  type EngineProjectFileScript,
} from "@nabla-engine/contracts";
import { parseEngineProjectFile } from "@nabla-engine/shared/engineProjectFile";

import { useProjectFileQuery } from "~/components/files/projectFilesQueryState";

const NO_SCRIPTS: ReadonlyArray<EngineProjectFileScript> = [];

export interface EngineProjectFileState {
  status: "loading" | "missing" | "invalid" | "valid";
  file: EngineProjectFile | null;
  scripts: ReadonlyArray<EngineProjectFileScript>;
}

export function useEngineProjectFileState(
  environmentId: EnvironmentId,
  cwd: string | null,
): EngineProjectFileState {
  const query = useProjectFileQuery(
    environmentId,
    cwd ?? "",
    NABLAENGINE_PROJECT_FILE_NAME,
    cwd !== null,
  );
  const contents = query.data && !query.data.truncated ? query.data.contents : null;
  const isPending = query.isPending;
  if (contents === null) {
    return {
      status: isPending ? "loading" : "missing",
      file: null,
      scripts: NO_SCRIPTS,
    } as const;
  }
  const file = parseEngineProjectFile(contents);
  if (file === null) {
    return { status: "invalid", file: null, scripts: NO_SCRIPTS } as const;
  }
  return { status: "valid", file, scripts: file.scripts ?? NO_SCRIPTS } as const;
}

export function useEngineProjectFileScripts(
  environmentId: EnvironmentId,
  cwd: string | null,
): ReadonlyArray<EngineProjectFileScript> {
  return useEngineProjectFileState(environmentId, cwd).scripts;
}
