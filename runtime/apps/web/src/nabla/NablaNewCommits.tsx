import { CircleAlertIcon } from "lucide-react";
import { useState } from "react";

import { Alert, AlertAction, AlertTitle } from "~/components/ui/alert";
import { Button } from "~/components/ui/button";

export function useSeenHead(pullRequest: string, shown: string | undefined, settled: boolean) {
  const [seen, setSeen] = useState<{ pullRequest: string; head?: string | null | undefined }>({
    pullRequest,
  });
  if (seen.pullRequest !== pullRequest) {
    setSeen({ pullRequest });
  } else if (seen.head === undefined && settled && shown !== undefined) {
    setSeen({ pullRequest, head: shown });
  }
  return {
    head: seen.head ?? shown,
    hasNewCommits: seen.head !== undefined && seen.head !== shown,
    markSeen: () => setSeen({ pullRequest, head: shown }),
    markOutdated: () =>
      setSeen((current) =>
        current.pullRequest === pullRequest ? { pullRequest, head: null } : current,
      ),
  };
}

export function NablaNewCommitsNotice({ onReview }: { onReview: () => void }) {
  return (
    <div className="shrink-0 px-4 pt-3">
      <Alert variant="warning">
        <CircleAlertIcon />
        <AlertTitle>New commits were added</AlertTitle>
        <AlertAction>
          <Button size="xs" variant="secondary" onClick={onReview}>
            Review changes
          </Button>
        </AlertAction>
      </Alert>
    </div>
  );
}
