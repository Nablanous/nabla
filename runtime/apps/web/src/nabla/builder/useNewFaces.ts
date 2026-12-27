import { useState } from "react";

import type { AgentFacePick, FacelessAgent, NablaBuilder } from "./builderHost";
import { useHostSource } from "./useHostSource";

/**
 * The faces Nabla saves proposed agents with, in their order; undefined until it can pick them and
 * without a host. Asked once for a card: saving one of its agents would change the next answer.
 * `known` says whether Nabla has read its agents, for a card that reads them by itself.
 */
export function useNewFaces(
  builder: NablaBuilder | null,
  agents: ReadonlyArray<FacelessAgent>,
  known?: boolean,
): ReadonlyArray<AgentFacePick> | undefined {
  // The bases come with the agents Nabla has, whose faces the new ones must differ from.
  const bases = useHostSource(known === undefined ? builder?.bases : undefined);
  const ready = known ?? bases?.data != null;
  const [faces, setFaces] = useState<ReadonlyArray<AgentFacePick>>();
  if (faces === undefined && ready && builder?.faces) setFaces(builder.faces(agents));
  return faces;
}
