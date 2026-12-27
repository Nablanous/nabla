import type { ScopedThreadRef } from "@nabla-engine/contracts";

import type { SideChatParentPanel } from "../lib/sideChatPane";
import { NablaAgentsPane } from "./agents/NablaAgentsPane";
import { readNablaHost } from "./native/host";
import type { NablaPanelView } from "./panelViews";

/** What a tab of Nabla's own shows in the right panel of `threadRef`. */
export function NablaPanelContent(props: {
  readonly view: NablaPanelView;
  readonly threadRef: ScopedThreadRef;
  readonly parentPanel: SideChatParentPanel;
}) {
  const { view, threadRef, parentPanel } = props;
  if (view.kind === "run") {
    const TeamRun = readNablaHost()?.views?.teamRun ?? null;
    return (
      <div
        className="flex h-full min-h-0 w-full flex-1 flex-col overflow-hidden"
        data-nabla-view="team-run"
      >
        {TeamRun === null ? null : <TeamRun runId={view.runId} asked={view} />}
      </div>
    );
  }
  return <NablaAgentsPane hostRef={threadRef} threadId={view.threadId} parentPanel={parentPanel} />;
}
