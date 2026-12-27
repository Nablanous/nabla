import type { SVGProps } from "react";

import { NABLA_MARK_PATH, NABLA_MARK_VIEW_BOX } from "~/nabla/nablaMark";

// Nabla: every place upstream shows the upstream wordmark shows the Nabla mark.
export function EngineWordmark(props: SVGProps<SVGSVGElement>) {
  return (
    <svg {...props} viewBox={NABLA_MARK_VIEW_BOX} xmlns="http://www.w3.org/2000/svg">
      <path d={NABLA_MARK_PATH} fill="currentColor" />
    </svg>
  );
}
