import type { NablaBuildTool } from "@nabla-engine/contracts";
import { useEffect, useState } from "react";

import { reviewText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { NablaErrorState } from "../ui";
import type { NablaBuilder } from "./builderHost";
import { Note, Working } from "./parts";

type Decision = Exclude<NablaBuildTool, { code: string }>["decision"];
type Providers = Awaited<ReturnType<NonNullable<NablaBuilder["decisionProviders"]>>>;

export function useDestinations(load: NablaBuilder["decisionProviders"]) {
  const [read, setRead] = useState<Providers | "failed" | null>(null);
  const [attempt, setAttempt] = useState(0);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- The host owns the list of approved recipients.
  useEffect(() => {
    if (!load) return;
    let current = true;
    void load().then(
      (data) => {
        if (current) setRead(data);
      },
      () => {
        if (current) setRead("failed");
      },
    );
    return () => {
      current = false;
    };
  }, [load, attempt]);
  const destination = (decision: Decision) =>
    load && Array.isArray(read)
      ? read.find((p) => p.provider === decision.provider && p.model === decision.model)
          ?.destination
      : undefined;
  const status = !load ? (
    <Note title="Only on this computer" />
  ) : read === null ? (
    <Working word="Loading…" />
  ) : read === "failed" ? (
    <NablaErrorState
      title="Couldn't load Decision APIs"
      onRetry={() => {
        setRead(null);
        setAttempt(attempt + 1);
      }}
    />
  ) : (
    <Note title="Unavailable on this server" />
  );
  return { destination, status };
}

export function DecisionPreview({
  decision,
  destination,
  providerLogo: ProviderLogo,
}: {
  readonly providerLogo: NablaBuilder["providerLogo"];
  readonly decision: Decision;
  readonly destination: string | undefined;
}) {
  const { hidden } = useInlineCardCopy();
  return (
    <span className="flex min-w-0 flex-col gap-2 wrap-anywhere">
      <span className="whitespace-pre-wrap">{reviewText(decision.question, hidden)}</span>
      {destination && (
        <span>
          Sends to{" "}
          {ProviderLogo && (
            <span className="mr-1 inline-flex align-middle">
              <ProviderLogo provider={decision.provider} size={16} />
            </span>
          )}
          {destination} · {reviewText(decision.model, hidden)}
        </span>
      )}
      <span className="flex flex-col gap-1 border-t border-border pt-2">
        {decision.examples.map(({ input, expect }, index) => (
          <span key={index} className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 whitespace-pre-wrap">{reviewText(input, hidden)}</span>
            <span className="max-w-1/2 font-medium text-foreground">
              {expect === null
                ? "Unsure"
                : expect === true
                  ? "Yes"
                  : expect === false
                    ? "No"
                    : reviewText(String(expect), hidden)}
            </span>
          </span>
        ))}
      </span>
    </span>
  );
}
