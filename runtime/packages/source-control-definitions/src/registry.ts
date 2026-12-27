import { makeSourceControlDefinitionRegistry } from "@nabla-engine/source-control-core/shared/definition";
import * as GitHub from "@nabla-engine/source-control-github/shared/definition";

/** GitHub is the built-in forge definition for Nabla. */
export const builtInSourceControlDefinitions = makeSourceControlDefinitionRegistry(
  [GitHub.definition],
  {
    claimChangeRequestUrlsFirst: [],
    recognizeRemotesIn: [GitHub.definition.kind],
  },
);
