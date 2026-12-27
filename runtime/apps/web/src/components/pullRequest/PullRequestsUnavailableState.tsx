import { RefreshIcon } from "~/components/ui/refresh-icon";
import { ExternalLinkIcon } from "lucide-react";

import { isNablaEmbedded } from "../../nabla/nablaEmbedded";
import { openInNabla } from "../../nabla/nablaOpen";
import { hostToConnect } from "../../nabla/pullRequestHost";
import { Button } from "../ui/button";
import { NablaErrorFold } from "../../nabla/ui/NablaErrorDetails";
import { Empty, EmptyHeader, EmptyMedia, EmptyTitle } from "../ui/empty";
import { PullRequestGlyph } from "./pullRequestIcons";

export function PullRequestsUnavailableState({
  title = "Could not load pull requests",
  error,
  failure,
  onRetry,
  refreshing = false,
  host,
}: {
  title?: string;
  error?: string;
  /** The typed error behind `error`: a host nobody is signed in to is connected, not retried. */
  failure?: unknown;
  onRetry?: () => void;
  refreshing?: boolean;
  host?: { readonly url: string; readonly openLabel: string };
}) {
  const unconnected = hostToConnect(failure);
  const opensSettings = unconnected !== null && isNablaEmbedded();
  return (
    <Empty className="scrollbar-gutter-both min-h-0 justify-center-safe overflow-y-auto [&>*]:shrink-0">
      <EmptyMedia variant="icon">
        <PullRequestGlyph.pullRequest />
      </EmptyMedia>
      <EmptyHeader>
        <EmptyTitle>
          {unconnected === null ? title : `Connect ${unconnected} to see pull requests`}
        </EmptyTitle>
      </EmptyHeader>
      {onRetry || host || opensSettings ? (
        <div className="flex flex-wrap justify-center gap-2">
          {opensSettings ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() => openInNabla({ place: "settings", section: "projects-git" })}
            >
              Open settings
            </Button>
          ) : null}
          {onRetry ? (
            <Button
              size="sm"
              variant="outline"
              onClick={onRetry}
              disabled={refreshing}
              aria-busy={refreshing}
            >
              <RefreshIcon size="sm" refreshing={refreshing} />
              Retry
            </Button>
          ) : null}
          {host ? (
            <Button
              size="sm"
              variant="outline"
              render={<a href={host.url} target="_blank" rel="noopener noreferrer" />}
            >
              <ExternalLinkIcon aria-hidden className="size-3.5" />
              {host.openLabel}
            </Button>
          ) : null}
        </div>
      ) : null}
      {error ? <NablaErrorFold text={error} /> : null}
    </Empty>
  );
}
