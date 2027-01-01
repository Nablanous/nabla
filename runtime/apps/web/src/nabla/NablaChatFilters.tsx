import { useAtomValue } from "@effect/atom-react";
import { EnvironmentId, type EnvironmentMachineKind } from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import { ChevronDownIcon, FolderIcon, FolderPlusIcon, MonitorIcon, PlusIcon } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { EnvironmentMachineIcon } from "../components/EnvironmentMachineIcon";
import { ProjectFavicon } from "../components/ProjectFavicon";
import { ComboboxTrigger } from "../components/ui/combobox";
import {
  Menu,
  MenuItem,
  MenuItemDetail,
  MenuPopup,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
  MenuTrigger,
} from "../components/ui/menu";
import { useLocalStorage } from "../hooks/useLocalStorage";
import { cn } from "../lib/utils";
import type { SidebarProjectSnapshot } from "../sidebarProjectGrouping";
import {
  useEnvironmentIdentities,
  useEnvironmentMachines,
  usePrimaryEnvironmentId,
} from "../state/environments";
import { environmentSummaries } from "../state/presentation";
import { useNablaEmbedded } from "./nablaEmbedded";
import { openInNabla } from "./nablaOpen";
import "./nablaSidebar.css";

const ALL = "all";
const CHOSEN_COMPUTER_KEY = "nabla:sidebar:computer";
const ChosenComputer = Schema.NullOr(EnvironmentId);

const createProject = () => openInNabla({ place: "workspace", action: "create-project" });
const manageComputers = () => openInNabla({ place: "settings", section: "connect" });

/**
 * The one computer whose chats the list shows, or null for all of them. It is kept for the next
 * visit, also while that computer is off: its chats stay in the list, so the choice still holds.
 */
export function useNablaChosenComputer(): readonly [
  EnvironmentId | null,
  (environmentId: EnvironmentId | null) => void,
] {
  const embedded = useNablaEmbedded();
  const known = useEnvironmentIdentities();
  const [kept, keep] = useLocalStorage(CHOSEN_COMPUTER_KEY, null, ChosenComputer);
  const chosen =
    embedded && known.length > 1 && known.some(({ environmentId }) => environmentId === kept)
      ? kept
      : null;
  return [chosen, keep];
}

/** A choice of what the chat list shows, in words: everything, or what it is narrowed to. */
function NablaFilterTrigger({
  narrowed,
  icon,
  className,
  children,
  ...props
}: ComponentProps<"button"> & { readonly narrowed: boolean; readonly icon: ReactNode }) {
  return (
    <button
      type="button"
      {...props}
      data-nabla-filter=""
      data-narrowed={narrowed ? "" : undefined}
      className={cn(
        "outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        className,
      )}
    >
      {icon}
      <span className="min-w-0 truncate">{children}</span>
      <ChevronDownIcon aria-hidden data-nabla-filter-chevron="" />
    </button>
  );
}

interface ListedComputer {
  readonly environmentId: EnvironmentId;
  readonly label: string;
  readonly machine: EnvironmentMachineKind;
  readonly state: "Offline" | "Connecting" | null;
}

/** Maps an environment's connection state to the sidebar label, or null when connected. */
export function listedComputerState(connectionState: string): ListedComputer["state"] {
  return connectionState === "connected"
    ? null
    : connectionState === "connecting" || connectionState === "reconnecting"
      ? "Connecting"
      : "Offline";
}

/** This computer first, then the others in the order they were added. */
function useListedComputers(): ReadonlyArray<ListedComputer> {
  const summaries = useAtomValue(environmentSummaries.environmentsAtom);
  const machines = useEnvironmentMachines();
  const primary = usePrimaryEnvironmentId();
  return summaries
    .map(({ environmentId, environmentLabel, connectionState }) => ({
      environmentId,
      label: environmentLabel,
      machine: machines.get(environmentId) ?? ("server" as const),
      state: listedComputerState(connectionState),
    }))
    .toSorted((a, b) => Number(b.environmentId === primary) - Number(a.environmentId === primary));
}

/** Empty-list message for a single chosen computer, naming offline/connecting before empty. */
export function NablaComputerEmptyLabel({
  environmentId,
  label,
  settledCount,
}: {
  readonly environmentId: EnvironmentId;
  readonly label: string;
  readonly settledCount: number;
}) {
  const computers = useListedComputers();
  const state = computers.find((computer) => computer.environmentId === environmentId)?.state;
  const text =
    state === "Offline"
      ? `${label} is offline`
      : state === "Connecting"
        ? `Connecting to ${label}`
        : `No ${settledCount > 0 ? "active threads" : "threads"} on ${label}${settledCount > 0 ? "" : " yet"}`;
  return <span>{text}</span>;
}

/** Whose chats the list shows: every computer's, or one's. The way to add a computer ends it. */
export function NablaComputerFilter({
  chosen,
  onChoose,
}: {
  readonly chosen: EnvironmentId | null;
  readonly onChoose: (environmentId: EnvironmentId | null) => void;
}) {
  const computers = useListedComputers();
  const several = computers.length > 1;
  const shown = several
    ? (computers.find(({ environmentId }) => environmentId === chosen) ?? null)
    : (computers[0] ?? null);
  if (computers.length === 0) return null;
  const label = shown?.label ?? "All computers";
  const icon =
    shown === null ? (
      <MonitorIcon aria-hidden />
    ) : (
      <EnvironmentMachineIcon kind={shown.machine} aria-hidden />
    );
  return (
    <Menu>
      <MenuTrigger
        data-testid="nabla-computer-filter"
        aria-label={several ? `Show chats on: ${label}` : `Computer: ${label}`}
        render={<NablaFilterTrigger narrowed={several && shown !== null} icon={icon} />}
      >
        {label}
      </MenuTrigger>
      <MenuPopup align="start" className="max-w-72 min-w-52">
        {several ? (
          <>
            <MenuRadioGroup
              aria-label="Computer"
              value={shown?.environmentId ?? ALL}
              onValueChange={(value: string) =>
                onChoose(value === ALL ? null : EnvironmentId.make(value))
              }
            >
              <MenuRadioItem value={ALL} closeOnClick>
                <span className="flex items-center gap-2">
                  <MonitorIcon aria-hidden className="text-muted-foreground" />
                  All computers
                </span>
              </MenuRadioItem>
              {computers.map((computer) => (
                <MenuRadioItem
                  key={computer.environmentId}
                  value={computer.environmentId}
                  closeOnClick
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <EnvironmentMachineIcon
                      kind={computer.machine}
                      aria-hidden
                      className="text-muted-foreground"
                    />
                    <span className="min-w-0 truncate">{computer.label}</span>
                    {computer.state === null ? null : (
                      <MenuItemDetail>{computer.state}</MenuItemDetail>
                    )}
                  </span>
                </MenuRadioItem>
              ))}
            </MenuRadioGroup>
            <MenuSeparator />
          </>
        ) : null}
        <MenuItem onClick={manageComputers}>
          <PlusIcon aria-hidden />
          {several ? "Manage computers…" : "Connect another computer…"}
        </MenuItem>
      </MenuPopup>
    </Menu>
  );
}

/** Which projects' chats the list shows. The sidebar's own project picker opens from it. */
export function NablaProjectFilterTrigger({
  chosen,
}: {
  readonly chosen: ReadonlyArray<SidebarProjectSnapshot>;
}) {
  const [first] = chosen;
  const label =
    first === undefined
      ? "All projects"
      : chosen.length === 1
        ? first.displayName
        : `${chosen.length} projects`;
  const icon =
    first !== undefined && chosen.length === 1 ? (
      <ProjectFavicon project={first} className="size-3.5 shrink-0" />
    ) : (
      <FolderIcon aria-hidden />
    );
  return (
    <ComboboxTrigger
      data-testid="nabla-project-filter"
      aria-label={`Show chats in: ${chosen.length > 1 ? chosen.map((project) => project.displayName).join(", ") : label}`}
      render={<NablaFilterTrigger narrowed={first !== undefined} icon={icon} />}
    >
      {label}
    </ComboboxTrigger>
  );
}

/** Ends the project picker, as the way to add a computer ends the other one. */
export function NablaCreateProjectItem({ onOpen }: { readonly onOpen: () => void }) {
  return (
    <div className="border-t border-border p-1">
      <button
        type="button"
        onClick={() => {
          onOpen();
          createProject();
        }}
        className="flex min-h-8 w-full cursor-pointer items-center gap-2 rounded-sm px-2 py-1 text-left text-base text-foreground outline-none hover:bg-foreground/[0.09] focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring sm:min-h-7 sm:text-sm"
      >
        <PlusIcon aria-hidden className="size-4 shrink-0 text-muted-foreground" />
        Create project
      </button>
    </div>
  );
}

/** Stands in the project picker's place while there is no project to pick. */
export function NablaCreateProjectButton() {
  return (
    <button
      type="button"
      data-nabla-filter=""
      onClick={createProject}
      className="outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
    >
      <FolderPlusIcon aria-hidden />
      <span className="min-w-0 truncate">Create project</span>
    </button>
  );
}

/** The line right above the chats: what they are narrowed to, always in sight. */
export function NablaChatFilters({
  computerScope,
  projectScope,
}: {
  readonly computerScope: ReactNode;
  readonly projectScope: ReactNode;
}) {
  return (
    <div data-testid="nabla-chat-filters" data-nabla-chat-filters="">
      {computerScope}
      {projectScope}
    </div>
  );
}
