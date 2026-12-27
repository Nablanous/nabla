import { useAtomValue } from "@effect/atom-react";
import { lazy, Suspense } from "react";

import { Dialog } from "../ui/dialog";
import { WizardHeader, WizardPopup } from "../ui/wizard";
import {
  anotherAppRequestAtom,
  closeUseInAnotherApp,
  openUseInAnotherApp,
} from "./useInAnotherAppDialogState";

export { openUseInAnotherApp };

const UseInAnotherAppDialogBody = lazy(() =>
  import("./UseInAnotherAppDialogBody").then((module) => ({
    default: module.UseInAnotherAppDialogBody,
  })),
);

/** Hosted once at the root, so Cmd-K and Settings can open it from anywhere. */
export function UseInAnotherAppDialogHost() {
  const request = useAtomValue(anotherAppRequestAtom);
  if (request === null) return null;
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : closeUseInAnotherApp())}>
      <WizardPopup>
        <Suspense fallback={<WizardHeader title="Use Nabla in another app (MCP)" />}>
          <UseInAnotherAppDialogBody requested={request.environmentId} />
        </Suspense>
      </WizardPopup>
    </Dialog>
  );
}
