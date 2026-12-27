import { Tooltip, TooltipTrigger, TooltipPopup } from "../ui/tooltip";
import type { EnvironmentId, PullRequestRef, PullRequestStack } from "@nabla-engine/contracts";
import { squashAtomCommandFailure } from "@nabla-engine/client-runtime/state/runtime";
import { RefreshCwIcon, TriangleAlertIcon } from "lucide-react";
import { useState } from "react";
import { useAtomCommand } from "~/state/use-atom-command";
import { pullRequestEnvironment } from "~/state/pullRequests";
import { Button } from "../ui/button";
import { Menu, MenuPopup, MenuTrigger, MenuItem, MenuGroup, MenuSeparator } from "../ui/menu";
import {
  Dialog,
  DialogPopup,
  DialogTitle,
  DialogDescription,
  DialogHeader,
  DialogPanel,
  DialogFooter,
} from "../ui/dialog";
import { readLocalApi } from "~/localApi";
import { toastManager } from "../ui/toast";
import type { ChangeRequestTerminology } from "~/sourceControlPresentation";
import { PullRequestStackLayers } from "./PullRequestStackLayers";
import { PullRequestStackHeader } from "./PullRequestStackHeader";
import { PullRequestStackLayerContent } from "./PullRequestStackLayerContent";
import { PullRequestGlyph } from "./pullRequestIcons";
import { readableFailure } from "./pullRequestDetail.logic";

export function PullRequestStackMenu({
  hostLabel,
  terminology,
  stack: latestStack,
  reference,
  environmentId,
  stale,
  canMerge,
  canRebase,
  pullRequestUrl,
  onSelect,
  onActed,
  notice,
  onRetry,
}: {
  hostLabel: string;
  terminology: ChangeRequestTerminology;
  notice?: string | null;
  onRetry?: (() => void) | undefined;
  stack: PullRequestStack;
  reference: PullRequestRef;
  environmentId: EnvironmentId;
  stale: boolean;
  canMerge: boolean;
  canRebase: boolean;
  pullRequestUrl: string;
  onSelect?: ((reference: PullRequestRef) => void) | undefined;
  onActed: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState(false);
  const [confirmedStack, setConfirmedStack] = useState(latestStack);
  const stack = confirmation ? confirmedStack : latestStack;
  const confirmRebase = () => {
    setConfirmedStack(latestStack);
    setConfirmation(true);
  };
  const [pending, setPending] = useState(false);
  const runAction = useAtomCommand(pullRequestEnvironment.runAction, { reportFailure: false });
  const top = stack.layers.at(-1);
  const unmerged = stack.layers.filter((layer) => layer.state !== "merged");
  const hasClosed = unmerged.some((layer) => layer.state !== "open");
  const position = stack.layers.findIndex((layer) => layer.number === reference.number) + 1;
  const selectedLayer = stack.layers[position - 1];
  const expectedStackHeads = unmerged.flatMap((layer) =>
    layer.headSha ? [{ number: layer.number, headSha: layer.headSha }] : [],
  );
  const hasUnknownHead = expectedStackHeads.length !== unmerged.length;
  const rebaseDisabled = pending || stale || hasUnknownHead || hasClosed || unmerged.length === 0;
  const run = async () => {
    if (pending || !confirmation || !canRebase || rebaseDisabled || !top?.headSha) return;
    const target = top;
    const actionHeads = expectedStackHeads;
    setPending(true);
    setConfirmation(false);
    const toastId = toastManager.add({
      type: "loading",
      title: "Rebasing stack...",
    });
    const result = await runAction({
      environmentId,
      input: {
        ...reference,
        number: target.number,
        stackNumber: stack.number,
        expectedStackHeads: actionHeads,
        action: "update-branch",
        updateMethod: "rebase",
      },
    });
    setPending(false);
    onActed();
    if (result._tag === "Failure") {
      toastManager.update(toastId, {
        type: "error",
        title: "Could not rebase the stack",
        description: readableFailure(
          squashAtomCommandFailure(result),
          "The host refused the rebase. Resolve the first conflicting layer and try again.",
        ),
      });
    } else {
      toastManager.update(toastId, {
        type: "success",
        title: "Stack rebased",
      });
    }
  };
  const reviewStack = () => void readLocalApi()?.shell.openExternal(pullRequestUrl);
  return (
    <>
      <Menu open={open} onOpenChange={setOpen}>
        <Tooltip>
          <TooltipTrigger
            render={
              <MenuTrigger
                render={
                  <Button
                    variant="ghost"
                    size="xs"
                    aria-label={`Stack ${stack.number}, layer ${position} of ${stack.layers.length}`}
                  />
                }
              >
                <PullRequestGlyph.stack aria-hidden className="size-3.5" /> {position}/
                {stack.layers.length}
                {onRetry ? <TriangleAlertIcon aria-hidden className="size-3 text-warning" /> : null}
              </MenuTrigger>
            }
          />
          <TooltipPopup>
            View stack #{stack.number}, layer {position} of {stack.layers.length}
            {notice ? ` · ${notice}` : null}
          </TooltipPopup>
        </Tooltip>
        <MenuPopup align="start">
          <MenuGroup>
            <PullRequestStackHeader number={stack.number} notice={notice} stale={!!onRetry} />
            {onRetry ? <MenuItem onClick={onRetry}>Retry stack refresh</MenuItem> : null}
            <PullRequestStackLayers
              stack={stack}
              reference={reference}
              pending={pending}
              onSelect={
                onSelect
                  ? (target) => {
                      setOpen(false);
                      onSelect(target);
                    }
                  : undefined
              }
            />
          </MenuGroup>
          {canMerge || canRebase ? (
            <>
              <MenuSeparator />
              {canMerge ? (
                <MenuItem onClick={reviewStack}>
                  <PullRequestGlyph.merged aria-hidden />
                  Review and merge on {hostLabel}
                </MenuItem>
              ) : null}
              {canRebase ? (
                <MenuItem disabled={rebaseDisabled} onClick={confirmRebase}>
                  <RefreshCwIcon aria-hidden />
                  Rebase stack
                </MenuItem>
              ) : null}
            </>
          ) : null}
        </MenuPopup>
      </Menu>
      {canMerge && selectedLayer?.state === "open" ? (
        <Button variant="secondary" size="xs" onClick={reviewStack}>
          <PullRequestGlyph.merged aria-hidden className="size-3.5" />
          Review and merge on {hostLabel}
        </Button>
      ) : null}
      <Dialog
        open={confirmation}
        onOpenChange={(value) => {
          if (!value) setConfirmation(false);
        }}
      >
        <DialogPopup className="max-w-md">
          <DialogHeader>
            <DialogTitle>
              Rebase {unmerged.length}{" "}
              {unmerged.length === 1 ? terminology.singular : terminology.plural}?
            </DialogTitle>
            <DialogDescription>
              Rebase the branches from bottom to top onto {stack.base}. This rewrites branch history
              and may restart checks. If a layer fails, earlier layers may already be updated.
            </DialogDescription>
          </DialogHeader>
          <DialogPanel>
            <ul className="max-h-48 space-y-1 overflow-y-auto text-sm">
              {unmerged.map((layer) => (
                <li
                  key={layer.number}
                  className="flex items-center gap-2 rounded-md bg-muted/50 px-3 py-2"
                >
                  <PullRequestStackLayerContent layer={layer} compact />
                </li>
              ))}
            </ul>
          </DialogPanel>
          <DialogFooter>
            <Button variant="secondary" onClick={() => setConfirmation(false)}>
              Cancel
            </Button>
            <Button onClick={() => void run()}>Rebase stack</Button>
          </DialogFooter>
        </DialogPopup>
      </Dialog>
    </>
  );
}
