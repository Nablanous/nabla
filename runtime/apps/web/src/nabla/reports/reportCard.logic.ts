import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { resolveEngineMcpToolId } from "@nabla-engine/shared/engineMcpToolPresentation";
import { compactDynamicToolOutput } from "@nabla-engine/shared/toolOutput";
import { readNablaHost, type NablaHostSource } from "../native/host";

export type ReportAction = "account" | "excerpt" | "send" | "dismiss";
export interface ReportReview {
  readonly status: "waiting";
  readonly title: string;
  readonly happened: string;
  readonly expected: string;
  readonly steps: readonly string[];
  readonly workaround: string;
  readonly system: string;
  readonly outgoing: string;
  readonly writable: boolean;
  readonly account: string | null;
  readonly withAccount: boolean;
  readonly available: boolean;
  readonly excerpt: string | null;
  readonly busy?: ReportAction;
  readonly error?: string;
}
type ReportView =
  | ReportReview
  | { readonly status: "queued" | "sent" | "not_sent"; readonly title: string }
  | { readonly status: "failed" }
  | { readonly status: "local" };

export interface ReportSource extends NablaHostSource<ReportView | null | undefined> {
  readonly retry: () => void;
  readonly act: (view: ReportReview, action: ReportAction) => Promise<void>;
}

export interface NablaReports {
  readonly follow: (id: string, threadId: string) => ReportSource;
}

export function reportCardOf(item: OrchestrationV2TurnItem): string | undefined {
  if (item.type !== "dynamic_tool" || item.status !== "completed" || !readNablaHost()?.reports)
    return;
  if (resolveEngineMcpToolId(item.toolName) !== "nabla_report_problem") return;
  const result = compactDynamicToolOutput(item.output);
  return result?.isError ? undefined : result?.report?.id;
}
