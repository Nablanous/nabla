import { useParams } from "@tanstack/react-router";

import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "../components/ui/empty";
import { SidebarInset } from "../components/ui/sidebar";
import { workspaceAreaProps } from "../lib/workspaceFocus";
import { isNablaBotChatSessionId, useNablaBotChats } from "./nablaBotChats";
import { readNablaHost } from "./native/host";

/**
 * `/nabla/bot-chat/$sessionId`: a personal-assistant bot conversation rendered full-pane inside
 * Chat via Nabla's native host view (`host.views.botChat`).
 */
export function NablaBotChatRoute() {
  const { sessionId } = useParams({ from: "/_chat/nabla/bot-chat/$sessionId" });
  const BotChatView = readNablaHost()?.views.botChat ?? null;
  const rows = useNablaBotChats();
  const valid = isNablaBotChatSessionId(sessionId);
  const current = valid ? rows.find((item) => item.id === sessionId) : undefined;
  const title = current?.title ?? "Assistant thread";

  return (
    <SidebarInset className="h-dvh min-h-0 overflow-hidden overscroll-y-none">
      <div
        {...workspaceAreaProps("nabla-bot-chat", 1, title)}
        className="flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden bg-background"
      >
        {BotChatView !== null && valid ? (
          <div
            className="flex min-h-0 w-full flex-1 flex-col overflow-hidden"
            data-nabla-view="bot-chat"
          >
            <BotChatView key={sessionId} sessionId={sessionId} />
          </div>
        ) : (
          <Empty className="flex-1">
            <EmptyHeader>
              <EmptyTitle>This thread isn't available here</EmptyTitle>
              <EmptyDescription>
                Open Chat in Nabla to view personal-assistant threads.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        )}
      </div>
    </SidebarInset>
  );
}
