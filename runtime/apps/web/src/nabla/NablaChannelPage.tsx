import { useParams } from "@tanstack/react-router";
import { HashIcon } from "lucide-react";

import { Empty, EmptyHeader, EmptyTitle } from "../components/ui/empty";
import { SidebarInset } from "../components/ui/sidebar";
import { WorkspaceBreadcrumb, WorkspaceBreadcrumbItem } from "../components/WorkspaceBreadcrumb";
import { WorkspacePageHeader } from "../components/WorkspacePageHeader";
import { isElectron } from "../env";
import { workspaceAreaProps } from "../lib/workspaceFocus";
import { isNablaChannelId, useNablaChannels } from "./nablaChannels";
import { readNablaHost } from "./native/host";

/**
 * `/nabla/channel/$channelId`: what people and agents say to each other in one of the person's
 * organization projects, drawn by Nabla's own view (`views.channel`) under the chat's header.
 */
export function NablaChannelRoute() {
  const { channelId } = useParams({ from: "/_chat/nabla/channel/$channelId" });
  const views = readNablaHost()?.views;
  const ChannelView = isNablaChannelId(channelId) ? (views?.channel ?? null) : null;
  const ChannelHead = ChannelView !== null ? (views?.channelHead ?? null) : null;
  const channel = useNablaChannels().find((row) => row.id === channelId);
  const title = channel?.name ?? "Channel";

  return (
    <SidebarInset className="h-dvh min-h-0 overflow-hidden overscroll-y-none">
      <div
        {...workspaceAreaProps("nabla-channel", 1, title)}
        className="flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden bg-background"
      >
        <WorkspacePageHeader
          electron={isElectron}
          // The window title's size and weight, as a teammate's session has them (nablaLook.css).
          data-nabla-team-header=""
        >
          <WorkspaceBreadcrumb ariaLabel="Channel breadcrumb">
            <WorkspaceBreadcrumbItem current className="gap-1.5">
              <HashIcon aria-hidden className="size-4 shrink-0 text-icon-muted" />
              <h1 className="truncate">{title}</h1>
            </WorkspaceBreadcrumbItem>
          </WorkspaceBreadcrumb>
          {ChannelHead !== null ? (
            <div className="ml-auto flex shrink-0 items-center">
              <ChannelHead channelId={channelId} />
            </div>
          ) : null}
        </WorkspacePageHeader>
        {ChannelView !== null ? (
          <div
            className="flex min-h-0 w-full flex-1 flex-col overflow-hidden"
            data-nabla-view="channel"
          >
            <ChannelView key={channelId} channelId={channelId} />
          </div>
        ) : (
          <Empty className="flex-1">
            <EmptyHeader>
              <EmptyTitle>This channel isn't available here</EmptyTitle>
            </EmptyHeader>
          </Empty>
        )}
      </div>
    </SidebarInset>
  );
}
