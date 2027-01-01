import { useThemeEditorStore } from "../components/settings/themeEditorStore";
import { laterPart } from "./laterPart";

export { AddProjectToMachineDialogHost } from "../components/AddProjectToMachineDialog";
export { CiRerunApproval } from "../components/CiRerunApproval";
export { ConnectDeviceApprovalCoordinator } from "../components/ConnectDeviceApprovalCoordinator";
export { ProjectCloneToastCoordinator } from "../components/ProjectCloneToastCoordinator";
export { ReopenClosedViewShortcut } from "../components/ReopenClosedViewShortcut";
export { ConnectOnboardingDialog } from "../components/cloud/ConnectOnboardingDialog";
export { RelayClientInstallDialog } from "../components/cloud/RelayClientInstallDialog";
export { DesktopAppActivationCoordinator } from "../components/desktop/DesktopAppActivationCoordinator";
export { DesktopWebLinkCoordinator } from "../components/desktop/DesktopWebLinkCoordinator";
export { RunningThreadKeepAlive } from "../components/desktop/RunningThreadKeepAlive";
export { SnapShotCoordinator } from "../components/desktop/SnapShotCoordinator";
export { SshPasswordPromptDialog } from "../components/desktop/SshPasswordPromptDialog";
export { UseInAnotherAppDialogHost } from "../components/mcp/UseInAnotherAppDialog";
export { ChatGptWelcomeCoordinator } from "../components/settings/ChatGptWelcomeCoordinator";

const ThemeEditor = laterPart(() =>
  import("../components/settings/ThemeEditorHost").then((module) => module.ThemeEditorHost),
);

/** Mounts the theme editor overlay only when an editor session opens (omitted in native Nabla). */
export function ThemeEditorHost() {
  const session = useThemeEditorStore((store) => store.session);
  return import.meta.env.VITE_NABLA_NATIVE === "true" || !session ? null : <ThemeEditor />;
}
