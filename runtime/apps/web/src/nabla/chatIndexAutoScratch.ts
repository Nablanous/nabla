import type { EnvironmentId } from "@nabla-engine/contracts";

export type AutoScratchPhase = "idle" | "starting" | "done";

export interface AutoStartScratchLandingInput {
  readonly bootstrapped: boolean;
  readonly isOnIndex: boolean;
  readonly projectCount: number;
  readonly hasActiveProject: boolean;
  readonly scratchEnvironmentId: EnvironmentId | null;
  readonly scratchPhase: AutoScratchPhase;
}

/** Auto-provision Scratch only on `/` with zero projects so leaving during bootstrap or archiving all projects never loops. */
export function shouldAutoStartScratchLanding(input: AutoStartScratchLandingInput): boolean {
  return (
    input.bootstrapped &&
    input.isOnIndex &&
    input.projectCount === 0 &&
    !input.hasActiveProject &&
    input.scratchEnvironmentId !== null &&
    input.scratchPhase === "idle"
  );
}

/** Suppress `NoProjectsHero` only while an empty-workspace auto-scratch attempt has yet to settle. */
export function isHoldingForAutoScratchLanding(input: AutoStartScratchLandingInput): boolean {
  return shouldAutoStartScratchLanding(input) || input.scratchPhase === "starting";
}
