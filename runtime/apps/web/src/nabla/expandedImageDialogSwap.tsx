import { useSyncExternalStore } from "react";

import type { ExpandedImagePreview } from "../components/chat/ExpandedImagePreview";
import { laterPart } from "./laterPart";

const original = () => import("../components/chat/ExpandedImageDialog");

const DialogHost = laterPart(() => original().then((module) => module.ExpandedImageDialogHost), {
  ahead: 3,
});

export const ExpandedImageDialog = laterPart(
  () => original().then((module) => module.ExpandedImageDialog),
  { ahead: 3 },
);

let hostDemanded = false;
const listeners = new Set<() => void>();

function demandHost(): void {
  if (hostDemanded) return;
  hostDemanded = true;
  for (const listener of listeners) listener();
}

function subscribeDemand(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function getDemandSnapshot(): boolean {
  return hostDemanded;
}

/**
 * Build-time swap for `ExpandedImageDialog` in `ChatView`: keeps the dialog (and unbash/video/zoom)
 * out of startup Chat JS until first opened. State lives solely inside `ExpandedImageDialog.tsx`.
 */
export function openExpandedImagePreview(threadKey: string, preview: ExpandedImagePreview): void {
  demandHost();
  void original().then((module) => module.openExpandedImagePreview(threadKey, preview));
}

export function ExpandedImageDialogHost({ threadKey }: { readonly threadKey: string }) {
  const demanded = useSyncExternalStore(subscribeDemand, getDemandSnapshot, getDemandSnapshot);
  return demanded ? <DialogHost threadKey={threadKey} /> : null;
}
