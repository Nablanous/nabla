import type { NablaSettingsPage } from "@nabla-engine/contracts";

import {
  keybindingSearchAnchorId,
  settingsForThisPlatform,
  SETTINGS_SEARCH_ITEMS,
  type SettingsSearchItem,
  type SettingsSearchItemId,
} from "../components/settings/settingsSearch";
import type { NablaSettingsSection } from "./nablaOpen";
import { NABLA_SETTINGS_PAGE_SECTIONS } from "./nablaSettingsPages.logic";

/** One engine setting that Nabla's own Settings search can find and show (Nabla D879). */
export interface NablaSettingsSearchEntry {
  /** The Nabla Settings section whose page draws it. */
  readonly section: NablaSettingsSection;
  /** The id of its row or section in that page. */
  readonly id: string;
  /** What to show while the row is not drawn: the section it would stand in. */
  readonly near?: string;
  /** Its row waits in the closed "Advanced" fold of `near`. */
  readonly folded?: true;
  readonly title: string;
  readonly terms: ReadonlyArray<string>;
  /** Ranks below the other settings: one of many keybindings. */
  readonly secondary?: true;
}

interface PageRow {
  readonly id: SettingsSearchItemId;
  /** The row's name on the framed page, when the page gives it another one. */
  readonly title?: string;
  /** For a row that is only drawn in some states: the section it stands in. */
  readonly near?: string;
  readonly folded?: true;
}

const row = (id: SettingsSearchItemId, more: Omit<PageRow, "id"> = {}): PageRow => ({
  id,
  ...more,
});
const folded = (id: SettingsSearchItemId, near: string): PageRow => ({ id, near, folded: true });

/** The rows each framed page draws, by their search ids (`NablaSettingsPage.tsx` decides which). */
export const NABLA_SETTINGS_PAGE_ROWS: Readonly<
  Partial<Record<NablaSettingsPage, ReadonlyArray<PageRow>>>
> = {
  notifications: [row("thread-notifications"), row("in-app-notifications")],
  chat: [
    row("composer-rich-text"),
    row("send-shortcut"),
    row("follow-up-behavior"),
    row("screen-reader-announcements"),
    row("screen-reader-window-title"),
    row("project-order"),
    row("delete-confirmation"),
  ],
  voice: [
    row("voice-microphone"),
    row("microphone-test"),
    row("dictation-shortcut-mode"),
    row("voice-transcription-destination"),
    row("speech-models", { near: "voice-transcription" }),
    row("speech-language", { near: "voice-transcription" }),
    folded("speech-hardware", "voice-transcription"),
    row("speech-silence-filtering"),
    row("remove-filler-words"),
    row("speech-dictionary"),
    row("speech-project-dictionary"),
    row("speech-post-processing"),
    row("speech-post-processing-model", { near: "speech-post-processing" }),
  ],
  threads: [
    row("default-model"),
    row("fallback-model"),
    row("default-permissions", { title: "Default permission for new threads" }),
    row("new-threads", { title: "Workspace for new threads" }),
    row("snooze-options"),
    row("text-generation-model"),
    folded("thread-title-instructions", "text-generation"),
    row("prompt-suggestions-beta"),
    row("continue-threads-after-server-update"),
  ],
  diffs: [row("diff-color-scheme"), row("pull-request-links-open-in-app")],
  "projects-git": [
    row("automatic-pull"),
    row("remove-agent-credits-on-merge"),
    row("pull-request-merge-method"),
    row("source-control-writing-style"),
    folded("follow-change-request-templates", "source-control-text-generation"),
    folded("source-control-writer-model", "source-control-text-generation"),
    row("review-guides"),
    row("storage-worktrees-location"),
    row("start-from-origin"),
    folded("worktree-submodules", "worktree-creation"),
    row("worktree-branch-naming"),
    row("storage-worktrees"),
    folded("storage-worktree-keep-when", "storage-worktrees"),
  ],
  browser: [row("agent-browser-access"), row("browser-search-engine")],
  "computer-use": [row("agent-computer-access")],
  connections: [
    row("remote-environments"),
    row("linked-environments", { near: "remote-environments" }),
    row("load-balancing", { near: "remote-environments" }),
    row("pull-request-routing", { near: "remote-environments" }),
  ],
  maintenance: [
    row("background-activity"),
    row("git-fetch-interval", { near: "background-activity" }),
    row("storage-artifacts"),
    row("storage-delete-now", { title: "Run the cleanup rules now" }),
    row("diagnostics", { title: "Processes, resource use and logs" }),
  ],
};

const KEYBINDING_ANCHOR = keybindingSearchAnchorId("chat.new").slice(0, -"chat.new".length);

const entry = (
  page: NablaSettingsPage,
  item: SettingsSearchItem,
  { title, near, folded: inFold }: Omit<PageRow, "id">,
): NablaSettingsSearchEntry => ({
  section: NABLA_SETTINGS_PAGE_SECTIONS[page],
  id: item.id,
  ...(near === undefined ? {} : { near }),
  ...(inFold ? { folded: true as const } : {}),
  title: title ?? item.title,
  terms: [...(title === undefined ? [] : [item.title]), ...(item.searchTerms ?? [])],
  ...(item.secondary ? { secondary: true as const } : {}),
});

/**
 * The engine settings Nabla's own Settings search can find: the rows its framed pages draw, under
 * the names the engine's own search gives them, and every keybinding.
 */
export function nablaSettingsSearch(): ReadonlyArray<NablaSettingsSearchEntry> {
  const items = new Map(
    settingsForThisPlatform(SETTINGS_SEARCH_ITEMS).map((item) => [item.id, item] as const),
  );
  const pages = Object.entries(NABLA_SETTINGS_PAGE_ROWS) as ReadonlyArray<
    readonly [NablaSettingsPage, ReadonlyArray<PageRow>]
  >;
  return [
    ...pages.flatMap(([page, rows]) =>
      rows.flatMap(({ id, ...more }) => {
        const item = items.get(id);
        return item === undefined ? [] : [entry(page, item, more)];
      }),
    ),
    ...[...items.values()]
      .filter((item) => item.id.startsWith(KEYBINDING_ANCHOR))
      .map((item) =>
        entry("keybindings", item, item.targetId === undefined ? {} : { near: item.targetId }),
      ),
  ];
}
