import {
  BotIcon,
  CableIcon,
  CalendarClockIcon,
  CoinsIcon,
  DatabaseIcon,
  FlaskConicalIcon,
  FolderIcon,
  GaugeIcon,
  InboxIcon,
  KeyRoundIcon,
  ListChecksIcon,
  MessageSquareIcon,
  ShieldCheckIcon,
  UserCheckIcon,
} from "lucide-react";

import { type CommandPaletteActionItem, ITEM_ICON_CLASS } from "../components/CommandPalette.logic";
import type { NablaOpenRequest } from "./nablaOpen";
import type { NablaView, NablaViewsBadges } from "./nablaViews";

export interface NablaPaletteOptions {
  readonly embedded?: boolean;
  readonly openShell?: (request: NablaOpenRequest) => boolean;
  readonly openAgent?: (agentId: string) => void;
  /** Whether the engine lists Del unrefused (`isDelAvailable`); Chat with Del shows only then. */
  readonly delAvailable?: boolean;
}

/** Nabla's Inbox, Tasks, and embedded shell places in the command palette. */
export function nablaViewPaletteItems(
  views: NablaViewsBadges | null,
  open: (view: NablaView) => Promise<void>,
  options: NablaPaletteOptions = {},
): ReadonlyArray<CommandPaletteActionItem> {
  const items: Array<CommandPaletteActionItem> = [];
  if (views !== null) {
    items.push(
      {
        kind: "action",
        value: "action:nabla-inbox",
        searchTerms: ["inbox", "approvals", "requests", "reports", "nabla"],
        title: "Open Inbox",
        icon: <InboxIcon className={ITEM_ICON_CLASS} />,
        run: () => open("inbox"),
      },
      {
        kind: "action",
        value: "action:nabla-tasks",
        searchTerms: ["tasks", "delegated", "board", "nabla"],
        title: "Open Tasks",
        icon: <ListChecksIcon className={ITEM_ICON_CLASS} />,
        run: () => open("tasks"),
      },
    );
  }
  if (options.embedded && options.openShell) {
    const openShell = options.openShell;
    items.push(
      {
        kind: "action",
        value: "action:nabla-agents",
        searchTerms: ["agents", "agent hub", "teams", "nabla", "hub"],
        title: "Open Agent Hub",
        icon: <BotIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "agents" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-routines",
        searchTerms: ["routines", "automations", "schedules", "proposals", "nabla"],
        title: "Open Routines",
        icon: <CalendarClockIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "routines" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-studio",
        searchTerms: ["studio", "evals", "workflows", "design", "nabla"],
        title: "Open Studio",
        icon: <FlaskConicalIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "studio" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-workspace",
        searchTerms: ["workspace", "projects", "repos", "nabla"],
        title: "Open Workspace",
        icon: <FolderIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "workspace" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-spend",
        searchTerms: ["spend", "cost", "budget", "cap", "approvals", "nabla"],
        title: "Open Spend & Cost Gate",
        icon: <CoinsIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "settings", section: "spend" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-memory-settings",
        searchTerms: ["memory", "core memory", "settings", "nabla"],
        title: "Open Memory Settings",
        icon: <DatabaseIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "settings", section: "memory" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-usage",
        searchTerms: ["usage", "tokens", "cost", "limits", "nabla"],
        title: "Open Usage",
        icon: <GaugeIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "usage" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-approvals-settings",
        searchTerms: ["approvals", "permissions", "ask before", "settings", "nabla"],
        title: "Open Approvals Settings",
        icon: <ShieldCheckIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "settings", section: "approvals" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-connect-settings",
        searchTerms: ["connect", "linked", "computers", "remote", "environments", "nabla"],
        title: "Open Computers Settings",
        icon: <CableIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "settings", section: "connect" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-api-keys-settings",
        searchTerms: ["api keys", "keys", "providers", "settings", "nabla"],
        title: "Open API Keys Settings",
        icon: <KeyRoundIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "settings", section: "api-keys" });
        },
      },
      {
        kind: "action",
        value: "action:nabla-agent-access-settings",
        searchTerms: ["agent access", "connected agents", "apps", "access", "settings", "nabla"],
        title: "Open Agent Access Settings",
        icon: <UserCheckIcon className={ITEM_ICON_CLASS} />,
        run: async () => {
          openShell({ place: "settings", section: "agent-access" });
        },
      },
    );
  }
  if (options.embedded && options.openAgent && options.delAvailable) {
    const openAgent = options.openAgent;
    items.push({
      kind: "action",
      value: "action:nabla-open-del",
      searchTerms: ["del", "design", "assistant", "nabla", "agent"],
      title: "Chat with Del",
      icon: <MessageSquareIcon className={ITEM_ICON_CLASS} />,
      run: async () => {
        openAgent("del");
      },
    });
  }
  return items;
}
