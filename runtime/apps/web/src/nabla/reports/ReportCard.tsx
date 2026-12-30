import type { EnvironmentId } from "@nabla-engine/contracts";
import { MegaphoneIcon } from "lucide-react";
import { useMemo, useState } from "react";

import { Button } from "../../components/ui/button";
import { Skeleton } from "../../components/ui/skeleton";
import { Switch } from "../../components/ui/switch";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { useHostSource } from "../builder/useHostSource";
import { CardFoot } from "../inlineCard/CardFoot";
import { NablaWorkRow } from "../NablaWorkLine";
import { readNablaHost } from "../native/host";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import type { ReportReview, ReportSource } from "./reportCard.logic";

const HERE = "Send from the original computer";
const STATUS = { sent: "Sent", queued: "Sending", not_sent: "Not sent" };
const icon = <MegaphoneIcon aria-hidden className="size-4 shrink-0 text-muted-foreground" />;

export function ReportCard({
  id,
  threadId,
  environmentId,
}: {
  readonly id: string;
  readonly threadId: string;
  readonly environmentId: EnvironmentId;
}) {
  const here = usePrimaryEnvironmentId() === environmentId;
  const reports = readNablaHost()?.reports;
  const source = useMemo(
    () => (here ? reports?.follow(id, threadId) : undefined),
    [here, reports, id, threadId],
  );
  const view = useHostSource(source);
  if (!source || view?.status === "local")
    return <NablaWorkRow icon={icon} label={HERE} wrapLabel />;
  if (view === null) return <NablaWorkRow icon={icon} label="Reported a Nabla problem" />;
  if (!view) return <Skeleton className="h-32 w-full" />;
  if (view.status === "failed")
    return <NablaErrorState title="Couldn't load report" onRetry={source.retry} />;
  if (view.status === "waiting") return <Review view={view} source={source} />;
  return (
    <div
      role="status"
      className="flex min-w-0 items-center gap-2 rounded-lg border border-border bg-card px-4 py-3 text-sm"
    >
      {icon}
      <bdi className="min-w-0 flex-1 truncate">{view.title}</bdi>
      <span className="text-xs text-muted-foreground">{STATUS[view.status]}</span>
    </div>
  );
}

function Review({ view, source }: { readonly view: ReportReview; readonly source: ReportSource }) {
  const [details, setDetails] = useState(false);
  const disabled = Boolean(view.busy);
  return (
    <div
      role="group"
      aria-label="Problem report"
      className="flex min-w-0 flex-col rounded-lg border border-border bg-card text-sm text-foreground"
    >
      <div className="flex min-w-0 flex-col gap-3 px-4 pt-4 pb-2 whitespace-pre-wrap wrap-anywhere">
        <div className="flex items-center gap-2 font-medium">{icon}Report this to Nabla?</div>
        <div className="flex min-w-0 flex-col gap-1.5 rounded-lg bg-muted/60 px-3 py-2">
          <bdi className="font-medium">{view.title}</bdi>
          <bdi>{view.happened}</bdi>
          {view.expected && <bdi>{view.expected}</bdi>}
          {view.steps.length > 0 && (
            <ol className="list-decimal pl-5">
              {view.steps.map((step, index) => (
                <li key={index}>
                  <bdi>{step}</bdi>
                </li>
              ))}
            </ol>
          )}
          {view.workaround && <bdi>{view.workaround}</bdi>}
          <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-2 text-xs text-muted-foreground">
            <bdi>{view.system}</bdi>
            <Button
              size="sm"
              variant="ghost"
              aria-expanded={details}
              onClick={() => setDetails(!details)}
            >
              Details
            </Button>
          </div>
          {details && (
            <pre
              tabIndex={0}
              className="max-h-[22lh] overflow-auto text-xs whitespace-pre-wrap wrap-anywhere [unicode-bidi:plaintext]"
            >
              {view.outgoing}
            </pre>
          )}
        </div>
        {view.writable && view.account && (
          <div className="flex min-w-0 items-center gap-2">
            <span>From</span>
            <bdi className="ml-auto min-w-0">{view.account}</bdi>
            <Switch
              aria-label="From"
              checked={view.withAccount}
              disabled={disabled}
              onCheckedChange={() => void source.act(view, "account")}
            />
          </div>
        )}
        {view.writable && view.available && (
          <div className="flex items-center justify-between gap-2">
            Include recent messages
            <Switch
              aria-label="Include recent messages"
              checked={view.excerpt !== null}
              disabled={disabled}
              onCheckedChange={() => void source.act(view, "excerpt")}
            />
          </div>
        )}
        {view.excerpt !== null && (
          <bdi className="max-h-48 overflow-auto rounded-lg bg-muted/60 px-3 py-2" tabIndex={0}>
            {view.excerpt}
          </bdi>
        )}
        {view.error && <NablaErrorState title={view.error} />}
        {!view.writable && <p className="pb-2 text-xs text-muted-foreground">{HERE}</p>}
      </div>
      {view.writable && (
        <CardFoot
          answers={
            <NablaApprovalActions
              reject={{
                label: "Don't send",
                disabled,
                onClick: () => void source.act(view, "dismiss"),
              }}
              approve={{
                label: "Send",
                disabled,
                busy: view.busy === "send",
                onClick: () => void source.act(view, "send"),
              }}
            />
          }
        />
      )}
    </div>
  );
}
