import type { ScheduledTaskWebhookEndpoint } from "@nabla-engine/contracts";
import { isLocalLoopbackHost } from "@nabla-engine/shared/hostClassification";

import { joinEndpointPathname } from "./environment/endpoint.ts";

export interface WebhookAddress {
  readonly address: string;
  readonly copyable: boolean;
  readonly note: string | null;
}

export function webhookAddress(
  endpoint: ScheduledTaskWebhookEndpoint,
  httpBaseUrl: string | null,
): WebhookAddress {
  if (endpoint.url !== null) {
    return { address: endpoint.url, copyable: true, note: null };
  }
  if (httpBaseUrl === null) {
    return {
      address: endpoint.path,
      copyable: false,
      note: "Link this environment to Connect for a public URL.",
    };
  }
  const url = new URL(httpBaseUrl);
  const parsedPath = new URL(endpoint.path, url.origin);
  url.pathname = joinEndpointPathname(url.pathname, parsedPath.pathname);
  url.search = parsedPath.search;
  url.hash = parsedPath.hash;
  return {
    address: url.href,
    copyable: true,
    note: isLocalLoopbackHost(url.hostname)
      ? "Only this computer can call this address. Link Connect for a public URL."
      : "Works wherever this environment's address is reachable, for example over Tailscale or your own proxy. Link Connect for a public URL.",
  };
}
