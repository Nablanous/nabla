import { FolderPlusIcon } from "lucide-react";

import {
  ADDON_ICON_CLASS,
  type CommandPaletteActionItem,
  type CommandPaletteGroup,
  type CommandPaletteSubmenuItem,
  ITEM_ICON_CLASS,
} from "../components/CommandPalette.logic";
import {
  type CommandPaletteProjectLocation,
  ProjectLocationDescription,
} from "../components/CommandPaletteProjectItems";
import { ProjectMonogram } from "../components/ProjectMonogram";
import { deriveProjectIdentity } from "../projectIdentity";
import type { NablaProject } from "./native/payloads";

// 엔진 자체 프로젝트를 더하는 팔레트 첫 화면의 항목. Nabla 안에서 New project 와 Add project 는 Nabla 로
// 돌린 Sources 화면(작성창의 고르기와 같은 줄)을 열고, Open WSL folder 는 뺀다(D697, 계약 6).
const SOURCES_ITEM_VALUES: ReadonlySet<string> = new Set([
  "action:new-project",
  "action:add-project",
]);
const DROPPED_ITEM_VALUES: ReadonlySet<string> = new Set(["action:add-project:wsl-folder"]);

/**
 * Inside Nabla, turns the palette's own New project and Add project into submenus on the Sources
 * routed to Nabla's Create project, in place, and drops Open WSL folder.
 */
export function forwardProjectPaletteItemsToNabla(
  items: Array<CommandPaletteActionItem | CommandPaletteSubmenuItem>,
  sourceGroups: ReadonlyArray<CommandPaletteGroup>,
): void {
  const forwarded = items.flatMap(
    (item): Array<CommandPaletteActionItem | CommandPaletteSubmenuItem> => {
      if (DROPPED_ITEM_VALUES.has(item.value)) return [];
      if (!SOURCES_ITEM_VALUES.has(item.value)) return [item];
      return [
        {
          kind: "submenu",
          value: item.value,
          searchTerms: item.searchTerms,
          title: item.title,
          icon: item.icon,
          addonIcon: <FolderPlusIcon className={ADDON_ICON_CLASS} />,
          groups: sourceGroups,
        },
      ];
    },
  );
  items.splice(0, items.length, ...forwarded);
}

/** Nabla's projects that Chat has not opened yet, as rows like the engine's own; `open` starts there. */
export function buildUnopenedNablaProjectItems(input: {
  readonly projects: ReadonlyArray<NablaProject>;
  readonly valuePrefix: string;
  readonly location: CommandPaletteProjectLocation | undefined;
  readonly open: (project: NablaProject) => void;
}): CommandPaletteActionItem[] {
  return input.projects.map((project) => {
    // The face the engine gives a project without an icon of its own, so it stays when opened.
    const face = deriveProjectIdentity(project.name);
    return {
      kind: "action",
      value: `${input.valuePrefix}:nabla:${project.projectId}`,
      searchTerms: [project.name, ...project.folders],
      title: project.name,
      description: (
        <ProjectLocationDescription location={input.location} workspaceRoot={project.folders[0]!} />
      ),
      icon: <ProjectMonogram text={face.monogram} color={face.color} className={ITEM_ICON_CLASS} />,
      run: async () => input.open(project),
    };
  });
}
