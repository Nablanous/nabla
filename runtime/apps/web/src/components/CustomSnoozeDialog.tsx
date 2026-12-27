import { lazy, Suspense, useEffect } from "react";
import { create } from "zustand";
import type { SnoozeChoice } from "./CustomSnoozeDialogBody";
import { Dialog, DialogDescription, DialogHeader, DialogPopup, DialogTitle } from "./ui/dialog";

const CustomSnoozeDialogBody = lazy(() =>
  import("./CustomSnoozeDialogBody").then((module) => ({ default: module.CustomSnoozeDialogBody })),
);

type Request = { readonly resolve: (choice: SnoozeChoice | null) => void };
const useRequest = create<{ request: Request | null }>(() => ({ request: null }));

export function requestCustomSnooze(): Promise<SnoozeChoice | null> {
  useRequest.getState().request?.resolve(null);
  return new Promise((resolve) => useRequest.setState({ request: { resolve } }));
}

function finish(choice: SnoozeChoice | null) {
  const request = useRequest.getState().request;
  useRequest.setState({ request: null });
  request?.resolve(choice);
}

export function CustomSnoozeDialogHost() {
  const request = useRequest((state) => state.request);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- resolves any pending snooze request promise with null when the dialog host unmounts
  useEffect(() => () => finish(null), []);
  if (!request) return null;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) finish(null);
      }}
    >
      <DialogPopup className="sm:max-w-md">
        <Suspense
          fallback={
            <DialogHeader>
              <DialogTitle>Custom snooze</DialogTitle>
              <DialogDescription>
                Choose when snoozed threads return to your inbox.
              </DialogDescription>
            </DialogHeader>
          }
        >
          <CustomSnoozeDialogBody onFinish={finish} />
        </Suspense>
      </DialogPopup>
    </Dialog>
  );
}
