import type { NablaSettingsPage } from "@nabla-engine/contracts";
import { Navigate, useBlocker, useNavigate, useParams } from "@tanstack/react-router";
import { ChevronLeftIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "../components/ui/button";
import { ConnectionsSettings } from "../components/settings/ConnectionsSettings";
import { DiagnosticsSettingsPanel } from "../components/settings/DiagnosticsSettings";
import {
  AgentBrowserAccessSetting,
  BrowserSearchEngineSetting,
} from "../components/settings/IntegrationsSettings";
import { KeybindingsSettingsPanel } from "../components/settings/KeybindingsSettings";
import { PromptSuggestionsRow } from "../components/settings/LabsSettingsPanel";
import { OpenSourceLicensesPanel } from "../components/settings/OpenSourceLicenses";
import { ScheduledTasksSettings } from "../components/settings/ScheduledTasksSettings";
import {
  ChatSettingsPanel,
  DiffsSettingsPanel,
  GeneralSettingsPanel,
  MaintenanceSettingsPanel,
  ThreadsSettingsPanel,
} from "../components/settings/SettingsPanels";
import {
  SettingsScopeProvider,
  useSettingsScope,
} from "../components/settings/SettingsScopeContext";
import { SourceControlSettingsPanel } from "../components/settings/SourceControlSettings";
import { VoiceSettingsPanel } from "../components/settings/VoiceSettingsPanel";
import { WorktreesSettingsPanel } from "../components/settings/WorktreesSettings";
import { SettingsPageContainer, SettingsSection } from "../components/settings/settingsLayout";
import { usePrimaryEnvironmentId } from "../state/environments";
import { AfterToolScan } from "./AfterToolScan";
import { ComputerUseSettingsPanel } from "./ComputerUseSettings";
import { useNablaEmbedded } from "./nablaEmbedded";
import { openInNabla } from "./nablaOpen";
import {
  framedNavigation,
  NABLA_SETTINGS_PAGE_ENGINE_PATHS,
  readNablaSettingsPage,
} from "./nablaSettingsPages.logic";
import { NablaErrorState } from "./ui";
import { type NablaSettingsEmbed, NablaSettingsEmbedContext } from "./useNablaSettingsEmbed";

interface PageDefinition {
  /** Whether its rows are written to the engine server, so they wait for its connection. */
  readonly needsServer: boolean;
  /** The framed page a subpage leads back to. */
  readonly parent?: NablaSettingsPage;
  readonly embed: NablaSettingsEmbed;
  readonly render: () => ReactNode;
}

const curation = (
  hidden: ReadonlyArray<string>,
  {
    titles = {},
    bare,
    tips = [],
    kept = [],
  }: {
    readonly titles?: Readonly<Record<string, string>>;
    readonly bare?: string;
    readonly tips?: ReadonlyArray<string>;
    readonly kept?: ReadonlyArray<string> | "all";
  } = {},
): NablaSettingsEmbed => ({
  hidden: new Set(hidden),
  titles,
  ...(bare === undefined ? {} : { bare }),
  tips: new Set(tips),
  kept: kept === "all" ? kept : new Set(kept),
});

// What each framed page shows, after Nabla's platform design 3.3: rows another Nabla place owns
// are left out by their search ids; rows from other engine pages join the section they belong to.
// Descriptions stay hidden (D752): `tips` moves one behind an info button for cost, privacy,
// security, deletion or a disabled button; `kept` holds controls and Computers' exposure state.
const NABLA_SETTINGS_PAGE_DEFINITIONS: Readonly<Record<NablaSettingsPage, PageDefinition>> = {
  notifications: {
    needsServer: false,
    embed: curation(["sidebar", "confirmations", "display"], {
      tips: ["thread-notifications"],
      bare: "notifications",
    }),
    render: () => <GeneralSettingsPanel />,
  },
  chat: {
    needsServer: false,
    // Nabla's Appearance owns the theme, contrast, glass, motion and fonts, so no engine
    // Appearance row is left here (D750).
    embed: curation(
      [
        // General: notifications have their own section; Nabla is English only, which empties
        // Display; quit is the desktop app's.
        "notifications",
        "display",
        "quit-confirmation",
      ],
      {
        tips: ["follow-up-behavior", "screen-reader-announcements", "screen-reader-window-title"],
      },
    ),
    render: () => (
      <>
        <ChatSettingsPanel />
        <GeneralSettingsPanel />
      </>
    ),
  },
  voice: {
    // The destination and the preferences are this client's, so they show without the server.
    needsServer: false,
    embed: curation([], {
      tips: [
        "voice-microphone",
        "microphone-test",
        "Translate to English",
        "Unload model",
        "speech-dictionary",
        "speech-project-dictionary",
        "Clean up transcripts",
        "Instructions",
        "speech-post-processing-model",
        "speech-correction-word",
      ],
      // Both say so when the chosen computer cannot transcribe.
      kept: ["voice-transcription-destination", "speech-models"],
    }),
    render: () => <VoiceSettingsPanel />,
  },
  threads: {
    needsServer: true,
    embed: curation(
      [
        // Projects are created in Nabla's Workspace, with its own sources.
        "new-projects",
        // Maintenance rows that live on their own Nabla sections, or in Agent Hub.
        "provider-update-checks",
        "background",
        "storage-cleanup",
        "storage-artifacts",
        "storage-database",
        "diagnostics-section",
      ],
      {
        titles: {
          "default-permissions": "Default permission for new threads",
          updates: "Restarts",
        },
        // The shell's section is called New threads too.
        bare: "project-defaults",
        tips: ["fallback-model", "text-generation-model", "prompt-suggestions-beta"],
      },
    ),
    render: () => (
      <>
        <ThreadsSettingsPanel />
        <SettingsPageContainer>
          <SettingsSection id="nabla-suggestions" title="Suggestions">
            <PromptSuggestionsRow />
          </SettingsSection>
        </SettingsPageContainer>
        <MaintenanceSettingsPanel />
      </>
    ),
  },
  diffs: {
    needsServer: false,
    embed: curation([]),
    render: () => <DiffsSettingsPanel />,
  },
  "projects-git": {
    needsServer: true,
    embed: curation([], {
      tips: [
        "automatic-pull",
        "remove-agent-credits-on-merge",
        "pull-request-merge-method",
        "source-control-writing-style",
        "review-guides",
        "review-guide-model",
        "source-control-writer-model",
        "start-from-origin",
        "Branch prefix",
        "Branch naming instructions",
        "storage-worktrees-location",
        "Delete worktrees with deleted threads",
        "Delete merged worktrees",
        "Delete inactive worktrees",
        "Delete settled worktrees",
        "Delete unchanged worktrees",
        "storage-worktree-keep-when",
      ],
    }),
    render: () => (
      <>
        <SourceControlSettingsPanel />
        <AfterToolScan>
          <WorktreesSettingsPanel />
        </AfterToolScan>
      </>
    ),
  },
  scheduled: {
    needsServer: true,
    embed: curation([]),
    render: () => <ScheduledTasksSettings />,
  },
  keybindings: {
    needsServer: true,
    // A keybinding row's description is its When editor, not an explanation.
    embed: curation([], { kept: "all" }),
    render: () => <KeybindingsSettingsPanel />,
  },
  browser: {
    needsServer: true,
    embed: curation([], { tips: ["agent-browser-access", "Custom search URL"] }),
    // The browser profiles, viewport and recording rows work only in the engine's desktop app.
    render: () => (
      <SettingsPageContainer>
        <SettingsSection id="browser-agent-access" title="Agent browser">
          <AgentBrowserAccessSetting />
          <BrowserSearchEngineSetting />
        </SettingsSection>
      </SettingsPageContainer>
    ),
  },
  "computer-use": {
    needsServer: true,
    // The shell's section already carries the page's name.
    embed: curation([], { titles: { "computer-use": "Apps" }, tips: ["agent-computer-access"] }),
    render: () => <ComputerUseSettingsPanel />,
  },
  connections: {
    needsServer: true,
    embed: curation([], {
      tips: ["publish-agent-activity", "hold-webhooks-while-offline", "connect-device-approval"],
      kept: ["nabla-engine-connect", "wsl-backend", "tailscale-https", "network-access"],
    }),
    render: () => <ConnectionsSettings view="environments" />,
  },
  maintenance: {
    needsServer: true,
    // Provider update checks go to Agent Hub, restarts to New threads, keep awake to Power.
    embed: curation(["updates", "keep-awake-while-agents-work"], {
      // A row says more than its section's heading or its own button does.
      titles: {
        "storage-delete-now": "Run the rules now",
        diagnostics: "Processes, resource use and logs",
      },
      bare: "background",
      tips: ["Delete old browser artifacts", "Delete old rotated logs", "storage-delete-now"],
    }),
    render: () => <MaintenanceSettingsPanel />,
  },
  diagnostics: {
    needsServer: true,
    parent: "maintenance",
    embed: curation([]),
    render: () => <DiagnosticsSettingsPanel />,
  },
  licenses: {
    needsServer: false,
    embed: curation([]),
    render: () => <OpenSourceLicensesPanel />,
  },
};

/** `/nabla/settings/$page`: one engine settings page for a section of Nabla's Settings. */
export function NablaSettingsRoute() {
  const { page: rawPage } = useParams({ from: "/_chat/nabla/settings/$page" });
  const page = readNablaSettingsPage(rawPage);
  const embedded = useNablaEmbedded();
  if (page === null) {
    return (
      <main className="flex h-dvh min-w-0 flex-1 items-center justify-center bg-background p-6">
        <NablaErrorState page title="This settings page does not exist." />
      </main>
    );
  }
  if (!embedded) {
    // On the engine web's own page the same settings live on its own page.
    return <Navigate to={NABLA_SETTINGS_PAGE_ENGINE_PATHS[page]} replace />;
  }
  return <FramedSettingsPage key={page} page={page} />;
}

function FramedSettingsPage({ page }: { readonly page: NablaSettingsPage }) {
  const definition = NABLA_SETTINGS_PAGE_DEFINITIONS[page];
  const primaryEnvironmentId = usePrimaryEnvironmentId();
  const navigate = useNavigate();
  useBlocker({
    enableBeforeUnload: false,
    shouldBlockFn: ({ next }) => {
      const where = framedNavigation(page, next.pathname);
      switch (where.kind) {
        case "stay":
          return false;
        case "frame":
          // After this navigation settles: the blocker is still deciding it.
          queueMicrotask(() => {
            void navigate({ to: "/nabla/settings/$page", params: { page: where.page } });
          });
          return true;
        case "shell":
          openInNabla(where.request);
          return true;
        case "drop":
          return true;
      }
    },
  });
  if (primaryEnvironmentId === null) {
    return <FrameNotice>Connecting to Chat.</FrameNotice>;
  }
  return (
    <SettingsScopeProvider
      search={{ machine: primaryEnvironmentId }}
      // A project's own values are changed in Nabla's Workspace.
      onChange={() => openInNabla({ place: "workspace" })}
    >
      <NablaSettingsEmbedContext value={definition.embed}>
        <main
          data-nabla-settings-page={page}
          className="flex h-dvh min-h-0 min-w-0 flex-1 flex-col overflow-y-auto bg-background [&_[data-settings-page-scroll]]:flex-none [&_[data-settings-page-scroll]]:overflow-visible"
        >
          {definition.parent !== undefined ? (
            <div className="px-3 pt-3 sm:px-4">
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  void navigate({
                    to: "/nabla/settings/$page",
                    params: { page: definition.parent! },
                  })
                }
              >
                <ChevronLeftIcon />
                Back
              </Button>
            </div>
          ) : null}
          {definition.needsServer ? (
            <ServerBoundary>{definition.render()}</ServerBoundary>
          ) : (
            definition.render()
          )}
        </main>
      </NablaSettingsEmbedContext>
    </SettingsScopeProvider>
  );
}

function ServerBoundary({ children }: { readonly children: ReactNode }) {
  const { scope, connectedEnvironments } = useSettingsScope();
  if (scope.kind === "unavailable" || connectedEnvironments.length === 0) {
    return <FrameNotice>Chat settings are available while Chat is running.</FrameNotice>;
  }
  return children;
}

function FrameNotice({ children }: { readonly children: ReactNode }) {
  return (
    <main className="flex h-dvh min-w-0 flex-1 items-center justify-center bg-background p-6">
      <p className="text-sm text-muted-foreground">{children}</p>
    </main>
  );
}
