import {
  NABLAENGINE_PROJECT_FILE_NAME,
  type EnvironmentId,
  type EngineProjectFile,
} from "@nabla-engine/contracts";
import { parseEngineProjectFile } from "@nabla-engine/shared/engineProjectFile";
import { executeAtomQuery } from "@nabla-engine/client-runtime/state/runtime";

import {
  getProjectFileQueryAtom,
  resolveProjectFileQueryData,
} from "~/components/files/projectFilesQueryState";
import { appAtomRegistry } from "~/rpc/atomRegistry";

export async function readEngineProjectFile(
  environmentId: EnvironmentId,
  workspaceRoot: string,
): Promise<EngineProjectFile | null> {
  const result = await executeAtomQuery(
    appAtomRegistry,
    getProjectFileQueryAtom(environmentId, workspaceRoot, NABLAENGINE_PROJECT_FILE_NAME),
    { reportDefect: false, reportFailure: false },
  );
  const data = resolveProjectFileQueryData(
    environmentId,
    workspaceRoot,
    NABLAENGINE_PROJECT_FILE_NAME,
    result._tag === "Success" ? result.value : null,
  );
  if (data === null || data.exists === false || data.truncated) return null;
  return parseEngineProjectFile(data.contents);
}
