import {
  FULL_ACCESS_OVERRIDE_QUESTION,
  fullAccessOverrideExplanation,
} from "@nabla-engine/client-runtime/state/thread-requests";
import type { ProviderApprovalOption } from "@nabla-engine/contracts";
import { TriangleAlertIcon } from "lucide-react";
import type { ComponentProps } from "react";
import { Button, InlineButton } from "../components/ui/button";
import { Popover, PopoverPopup, PopoverTrigger } from "../components/ui/popover";
import { cn } from "../lib/utils";
import type { PendingApproval } from "../session-logic";
import { askedCommand } from "./askedCommand.logic";
import "./nablaTimeline.css";

const KIND_TEXT = {
  command: { question: "Run this?", detail: "Command" },
  "file-change": { question: "Edit files?", detail: "File change" },
  "file-read": { question: "Read files?", detail: "File to read" },
  permission: { question: "Use this app?", detail: "Permission request" },
  "mcp-elicitation": { question: "Use this app?", detail: "App access request" },
} satisfies Record<PendingApproval["requestKind"], { question: string; detail: string }>;
// An agent that asks to open a web page sends only its address (D845).
const WEB_PAGE_TEXT = { question: "Open this page?", detail: "Web page" };
const WEB_ADDRESS = /^https?:\/\/\S+$/iu;

const DEFAULT_OPTIONS = [
  { decision: "accept", label: "Allow once" },
  { decision: "acceptForSession", label: "Always allow" },
  { decision: "decline", label: "Deny" },
] satisfies ReadonlyArray<ProviderApprovalOption>;
// The engine names the same answers in other words when it leaves one of them out.
const OWN_WORDS: Readonly<Record<string, string>> = {
  Approve: "Allow once",
  "Always allow this session": "Always allow",
  Decline: "Deny",
};

const rank = (decision: ProviderApprovalOption["decision"]) =>
  decision === "accept" ? 0 : decision === "acceptForSession" ? 1 : decision === "decline" ? 2 : 3;

// Folder paths stay inside Details: the card's surface shows no paths.
export function NablaApprovalCard({
  approval,
  source,
  workspaceRoot,
  disabled,
  onDecide,
  error,
  className,
  ...props
}: Omit<ComponentProps<"div">, "children"> & {
  approval: PendingApproval;
  source?: string | undefined;
  workspaceRoot?: string | undefined;
  disabled: boolean;
  onDecide?: ((decision: ProviderApprovalOption["decision"]) => void) | undefined;
  error?: string | null | undefined;
}) {
  const isWebPage = approval.requestKind === "command" && WEB_ADDRESS.test(approval.detail ?? "");
  const text = isWebPage ? WEB_PAGE_TEXT : KIND_TEXT[approval.requestKind];
  const live = approval.responseCapability === "live";
  const options: ReadonlyArray<ProviderApprovalOption> = (approval.options ?? DEFAULT_OPTIONS)
    .map((option) => ({ ...option, label: OWN_WORDS[option.label] ?? option.label }))
    .toSorted((left, right) => rank(left.decision) - rank(right.decision));
  const folder = approval.cwd ?? workspaceRoot;
  const asked = approval.detail ?? "";
  // A tool of Nabla itself says in its first line what it does: that line is the question.
  const [ownAction, ...ownArguments] = approval.appName === "Nabla" ? asked.split("\n") : [];
  const shown = ownAction
    ? ownArguments.join("\n")
    : (approval.requestKind === "command" ? askedCommand(asked) : asked) || text.detail;
  const runsMore = approval.requestKind === "command" && asked !== "" && shown !== asked;
  return (
    <div
      role="group"
      data-nabla-approval-card=""
      className={cn("space-y-2.5 rounded-xl border border-input bg-card p-3 text-sm", className)}
      {...props}
    >
      <div className="space-y-1">
        <div className="flex min-w-0 items-center gap-2">
          <TriangleAlertIcon aria-hidden className="size-4 shrink-0 text-warning" />
          <span className="min-w-0 font-semibold text-foreground wrap-anywhere">
            {ownAction
              ? `${ownAction}?`
              : approval.appName
                ? `Use ${approval.appName}?`
                : text.question}
          </span>
          {source ? (
            <span className="ml-auto min-w-0 truncate text-xs text-muted-foreground">{source}</span>
          ) : null}
        </div>
        {approval.reason ? (
          <p className="text-muted-foreground select-text wrap-anywhere">{approval.reason}</p>
        ) : null}
      </div>
      {shown ? (
        <code
          aria-label={text.detail}
          className="block max-h-40 min-w-0 overflow-auto whitespace-pre-wrap rounded-lg bg-muted px-3 py-2 font-mono text-xs leading-5 text-foreground select-text wrap-anywhere [scrollbar-width:thin] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/70"
          data-approval-detail="complete"
          tabIndex={0}
        >
          {shown}
        </code>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        {live && onDecide ? (
          options.map((option) => (
            <Button
              key={option.decision}
              size="sm"
              variant={option.decision === "accept" ? "default" : "secondary"}
              disabled={disabled}
              aria-description={option.warning}
              onClick={() => {
                if (!disabled) onDecide(option.decision);
              }}
            >
              {option.label}
            </Button>
          ))
        ) : !live ? (
          <span className="text-xs text-warning">Restart the agent to respond</span>
        ) : null}
        {approval.fullAccessOverride ? (
          <Popover>
            <PopoverTrigger openOnHover render={<InlineButton tone="muted" />}>
              {FULL_ACCESS_OVERRIDE_QUESTION}
            </PopoverTrigger>
            <PopoverPopup
              aria-label={FULL_ACCESS_OVERRIDE_QUESTION}
              tooltipStyle
              side="top"
              className="max-w-[min(22rem,calc(100vw-2rem))] whitespace-normal"
            >
              {fullAccessOverrideExplanation(approval.fullAccessOverride)}
            </PopoverPopup>
          </Popover>
        ) : null}
      </div>
      {live
        ? options.map((option) =>
            option.warning ? (
              <p key={option.decision} className="text-xs text-foreground wrap-anywhere">
                <span className="font-medium">{option.label}:</span> {option.warning}
              </p>
            ) : null,
          )
        : null}
      {error ? (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      ) : null}
      {folder || runsMore ? (
        <details className="text-xs" data-nabla-approval-details="">
          <summary className="cursor-pointer select-none text-muted-foreground hover:text-foreground">
            Details
          </summary>
          <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
            {folder ? (
              <>
                <dt className="text-muted-foreground">{approval.cwd ? "Folder" : "Workspace"}</dt>
                <dd className="font-mono text-foreground break-all">{folder}</dd>
              </>
            ) : null}
            {runsMore ? (
              <>
                <dt className="text-muted-foreground">Runs</dt>
                <dd className="font-mono text-foreground break-all">{asked}</dd>
              </>
            ) : null}
          </dl>
        </details>
      ) : null}
    </div>
  );
}
