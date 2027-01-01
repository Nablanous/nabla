import { createFileRoute } from "@tanstack/react-router";

import { NablaChannelRoute } from "../nabla/NablaChannelPage";

export const Route = createFileRoute("/_chat/nabla/channel/$channelId")({
  component: NablaChannelRoute,
});
