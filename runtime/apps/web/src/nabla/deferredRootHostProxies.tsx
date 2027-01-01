import { useAtomValue } from "@effect/atom-react";

import { chatStoodAtom } from "./idlePrefetch";
import { laterPart } from "./laterPart";

function makeDeferredHost(name: keyof typeof import("./DeferredRootHosts")) {
  const Host = laterPart(() => import("./DeferredRootHosts").then((module) => module[name]));
  return function DeferredRootHostProxy() {
    return useAtomValue(chatStoodAtom) ? <Host /> : null;
  };
}

/**
 * Proxies for root modal and coordinator hosts in `routes/__root.tsx`: waits until Chat stands
 * (`chatStoodAtom`) before loading `DeferredRootHosts`, leaving the root route JSX untouched (D927).
 */
export const AddProjectToMachineDialogHost = makeDeferredHost("AddProjectToMachineDialogHost");
export const ChatGptWelcomeCoordinator = makeDeferredHost("ChatGptWelcomeCoordinator");
export const CiRerunApproval = makeDeferredHost("CiRerunApproval");
export const ConnectDeviceApprovalCoordinator = makeDeferredHost(
  "ConnectDeviceApprovalCoordinator",
);
export const ConnectOnboardingDialog = makeDeferredHost("ConnectOnboardingDialog");
export const DesktopAppActivationCoordinator = makeDeferredHost("DesktopAppActivationCoordinator");
export const DesktopWebLinkCoordinator = makeDeferredHost("DesktopWebLinkCoordinator");
export const ProjectCloneToastCoordinator = makeDeferredHost("ProjectCloneToastCoordinator");
export const RelayClientInstallDialog = makeDeferredHost("RelayClientInstallDialog");
export const ReopenClosedViewShortcut = makeDeferredHost("ReopenClosedViewShortcut");
export const RunningThreadKeepAlive = makeDeferredHost("RunningThreadKeepAlive");
export const SnapShotCoordinator = makeDeferredHost("SnapShotCoordinator");
export const SshPasswordPromptDialog = makeDeferredHost("SshPasswordPromptDialog");
export const UseInAnotherAppDialogHost = makeDeferredHost("UseInAnotherAppDialogHost");

const DeferredThemeEditorHost = makeDeferredHost("ThemeEditorHost");
export function ThemeEditorHost() {
  if (import.meta.env.VITE_NABLA_NATIVE === "true") return null;
  return <DeferredThemeEditorHost />;
}
