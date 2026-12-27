import { createFileRoute } from "@tanstack/react-router";

import { NablaBotChatRoute } from "../nabla/NablaBotChatPage";

export const Route = createFileRoute("/_chat/nabla/bot-chat/$sessionId")({
  component: NablaBotChatRoute,
});
