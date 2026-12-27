import { useState } from "react";

import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "../components/ui/empty";
import { SidebarInset } from "../components/ui/sidebar";
import { WorkspaceBreadcrumb, WorkspaceBreadcrumbItem } from "../components/WorkspaceBreadcrumb";
import { WorkspacePageHeader } from "../components/WorkspacePageHeader";
import { isElectron } from "../env";
import { workspaceAreaProps } from "../lib/workspaceFocus";
import { readNablaHost } from "./native/host";
import { type NablaView, useShownNablaView } from "./nablaViews";

const VIEW_TITLES = { inbox: "Inbox", tasks: "Tasks" } as const satisfies Record<NablaView, string>;

/**
 * The `/nabla/inbox` and `/nabla/tasks` routes draw nothing themselves: `NablaViewHost`, which the
 * chat layout keeps mounted, draws their page, so the view outlives the route.
 */
export function NablaViewRoute() {
  return null;
}

/**
 * Nabla's Inbox and Tasks pages (interface 6). Each page is made on its first visit and then kept,
 * hidden, while the person is on a thread or in Settings, so coming back keeps its state.
 */
export function NablaViewHost() {
  const shownView = useShownNablaView();
  const [visited, setVisited] = useState<ReadonlyArray<NablaView>>(() =>
    shownView === null ? [] : [shownView],
  );
  if (shownView !== null && !visited.includes(shownView)) setVisited([...visited, shownView]);
  return visited.map((view) => <NablaViewPage key={view} view={view} shown={view === shownView} />);
}

function NablaViewPage({ view, shown }: { view: NablaView; shown: boolean }) {
  // Nabla's own view, in this React tree (the native host's `views`).
  const View = readNablaHost()?.views[view] ?? null;
  const title = VIEW_TITLES[view];

  return (
    <SidebarInset
      className="h-dvh min-h-0 overflow-hidden overscroll-y-none"
      // A hidden page is not the main area, which the swipe bounds and the browser chrome color
      // look up by this slot.
      hidden={!shown}
      data-slot={shown ? "sidebar-inset" : "nabla-view-hidden"}
    >
      <div
        {...workspaceAreaProps(`nabla-${view}`, 1, title)}
        className="flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden bg-background"
      >
        <WorkspacePageHeader electron={isElectron}>
          <WorkspaceBreadcrumb ariaLabel={`${title} breadcrumb`}>
            <WorkspaceBreadcrumbItem current>
              <h1 className="truncate">{title}</h1>
            </WorkspaceBreadcrumbItem>
          </WorkspaceBreadcrumb>
        </WorkspacePageHeader>
        {View === null ? (
          <Empty className="flex-1">
            <EmptyHeader>
              <EmptyTitle>{title} isn't available here</EmptyTitle>
              <EmptyDescription>Open Chat in Nabla to see your {title}.</EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : (
          <div
            className="flex min-h-0 w-full flex-1 flex-col overflow-hidden"
            data-nabla-view={view}
          >
            <View shown={shown} />
          </div>
        )}
      </div>
    </SidebarInset>
  );
}
