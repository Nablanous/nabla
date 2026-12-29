import { turnItemDetailRevision } from "@nabla-engine/client-runtime/work-log/item-detail";
import type { OrchestrationV2ProjectedTurnItem } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { use } from "react";

import { TimelineRowCtx } from "../../components/chat/timelineRowContext";
import { Skeleton } from "../../components/ui/skeleton";
import { useTurnItemDetail } from "../../state/queries";
import { NablaErrorState } from "../ui";
import { AgentCard } from "./AgentCard";
import { AskCard } from "./AskCard";
import { buildCallOf } from "./buildCard.logic";
import { ChangeAgentsCard } from "./ChangeAgentsCard";
import { EvalsCard } from "./EvalsCard";
import { ProviderCard } from "./ProviderCard";
import { SwarmCard } from "./SwarmCard";
import { StructureCard, SummaryCard } from "./TeamCard";
import { TestCard } from "./TestCard";
import { ToolsCard } from "./ToolsCard";
import { useBuildCard } from "./useBuildCard";

/** A `nabla_build_*` call in the chat, as the card the person answers (interface 6). */
export default function BuildCard({ row }: { readonly row: OrchestrationV2ProjectedTurnItem }) {
  const { activeThreadEnvironmentId: environmentId, runs, turnItemSource } = use(TimelineRowCtx);
  const { item } = row;
  const sent = buildCallOf(item);
  // The timeline carries a long plan only as a summary.
  const detail = useTurnItemDetail(
    sent !== null
      ? null
      : {
          environmentId,
          threadId: row.sourceThreadId,
          itemId: row.sourceItemId,
          revision: turnItemDetailRevision(item),
        },
    turnItemSource?.detail,
  );
  const card = useBuildCard(row);
  const call = sent ?? buildCallOf(detail.data?.item);
  // Nabla 의 카드는 요약이 아닌 호출 전체에서 읽는다.
  const whole = sent !== null ? item : (detail.data?.item ?? item);
  if (call === null) {
    return detail.isPending ? (
      <Skeleton shape="card" className="h-40" aria-label="Loading" />
    ) : (
      <NablaErrorState title="Couldn't load this card" onRetry={detail.refresh} />
    );
  }
  const shared = { card, environmentId };
  const at = { thread: item.threadId, item: item.id };
  switch (call.tool) {
    case "nabla_build_ask":
      return <AskCard input={call.input} {...shared} />;
    case "nabla_change_agents":
      return (
        <ChangeAgentsCard
          card={card}
          key={item.id}
          plan={{
            ...call.input,
            threadId: item.threadId,
            messageId: item.id,
            proposedAt: DateTime.formatIso(item.startedAt ?? item.completedAt ?? item.updatedAt),
          }}
        />
      );
    case "nabla_build_agent":
      return (
        <AgentCard
          input={call.input}
          {...shared}
          item={whole}
          chat={{
            driver: item.nativeItemRef?.driver,
            model: runs.find((run) => run.id === item.runId)?.modelSelection.model,
          }}
        />
      );
    case "nabla_build_team":
    case "nabla_build_workflow":
      return <StructureCard input={call.input} {...shared} item={whole} />;
    case "nabla_build_tools":
      return <ToolsCard input={call.input} {...shared} />;
    case "nabla_build_evals":
      return <EvalsCard input={call.input} card={card} />;
    case "nabla_build_summary":
      return <SummaryCard input={call.input} {...shared} />;
    case "nabla_build_swarm":
      return <SwarmCard input={call.input} {...shared} at={at} />;
    case "nabla_build_test":
      return <TestCard input={call.input} {...shared} at={at} />;
    case "nabla_build_provider":
      return <ProviderCard input={call.input} card={card} />;
  }
}
