import { startBrowserProfileReporting } from "../browser/BrowserProfileReporter";
import { startPreviewTitleRecording } from "../browserHistoryStore";
import { registerOpenFavoriteEditorCommand } from "../components/chat/OpenInPickerShortcut";
import { startSshPasswordPromptQueue } from "../components/desktop/SshPasswordPromptDialog";
import { startHostFreezeToasts } from "../components/HostFreezeToastCoordinator";
import { startKeybindingsUpdateToasts } from "../components/KeybindingsUpdateToast";
import { startLegacyThreadMigrationToast } from "../components/LegacyThreadMigrationToast";
import { startPermissionUpdateNotices } from "../components/PermissionUpdateNotice";
import { startSlowRpcRequestToasts } from "../components/SlowRpcRequestToastCoordinator";
import { startThreadVisitedMigration } from "../hooks/useThreadVisitedMigration";
import type { AppRouter } from "../router";
import { appAtomRegistry } from "../rpc/atomRegistry";
import { installCommandPaletteCommands } from "../shortcuts/commandPaletteCommands";

let started = false;

/** Secondary background coordinators started after Chat stands so they stay out of initial JS. */
export function startDeferredAppServices(router: AppRouter, quick: boolean): void {
  if (started) return;
  started = true;
  startPreviewTitleRecording();
  startBrowserProfileReporting();
  if (!quick) installCommandPaletteCommands(router);
  registerOpenFavoriteEditorCommand();
  startThreadVisitedMigration(appAtomRegistry);
  startSshPasswordPromptQueue();
  startKeybindingsUpdateToasts();
  startSlowRpcRequestToasts();
  startHostFreezeToasts();
  startLegacyThreadMigrationToast();
  startPermissionUpdateNotices(router);
}
