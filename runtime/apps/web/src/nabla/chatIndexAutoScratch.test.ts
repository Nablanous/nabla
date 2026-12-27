import type { EnvironmentId } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import {
  isHoldingForAutoScratchLanding,
  shouldAutoStartScratchLanding,
} from "./chatIndexAutoScratch";

const ENV_ID = "env-local" as EnvironmentId;

describe("shouldAutoStartScratchLanding", () => {
  it("auto-starts scratch when bootstrapped on `/` with zero projects and a scratch-capable environment", () => {
    const input = {
      bootstrapped: true,
      isOnIndex: true,
      projectCount: 0,
      hasActiveProject: false,
      scratchEnvironmentId: ENV_ID,
      scratchPhase: "idle" as const,
    };
    expect(shouldAutoStartScratchLanding(input)).toBe(true);
    expect(isHoldingForAutoScratchLanding(input)).toBe(true);
  });

  it("does not auto-start or hold blank while navigating away from `/`", () => {
    const away = {
      bootstrapped: true,
      isOnIndex: false,
      projectCount: 0,
      hasActiveProject: false,
      scratchEnvironmentId: ENV_ID,
      scratchPhase: "idle" as const,
    };
    expect(shouldAutoStartScratchLanding(away)).toBe(false);
    expect(isHoldingForAutoScratchLanding(away)).toBe(false);
  });

  it("holds blank only while starting, and releases to NoProjectsHero once done", () => {
    const starting = {
      bootstrapped: true,
      isOnIndex: true,
      projectCount: 0,
      hasActiveProject: false,
      scratchEnvironmentId: ENV_ID,
      scratchPhase: "starting" as const,
    };
    expect(shouldAutoStartScratchLanding(starting)).toBe(false);
    expect(isHoldingForAutoScratchLanding(starting)).toBe(true);

    const done = { ...starting, scratchPhase: "done" as const };
    expect(shouldAutoStartScratchLanding(done)).toBe(false);
    expect(isHoldingForAutoScratchLanding(done)).toBe(false);
  });

  it("does not auto-start before environments finish bootstrapping", () => {
    const input = {
      bootstrapped: false,
      isOnIndex: true,
      projectCount: 0,
      hasActiveProject: false,
      scratchEnvironmentId: ENV_ID,
      scratchPhase: "idle" as const,
    };
    expect(shouldAutoStartScratchLanding(input)).toBe(false);
    expect(isHoldingForAutoScratchLanding(input)).toBe(false);
  });

  it("does not auto-start when any project exists (active or archived)", () => {
    expect(
      shouldAutoStartScratchLanding({
        bootstrapped: true,
        isOnIndex: true,
        projectCount: 1,
        hasActiveProject: true,
        scratchEnvironmentId: ENV_ID,
        scratchPhase: "idle",
      }),
    ).toBe(false);

    expect(
      shouldAutoStartScratchLanding({
        bootstrapped: true,
        isOnIndex: true,
        projectCount: 1,
        hasActiveProject: false,
        scratchEnvironmentId: ENV_ID,
        scratchPhase: "idle",
      }),
    ).toBe(false);
  });

  it("falls back to NoProjectsHero when scratch is unavailable", () => {
    const input = {
      bootstrapped: true,
      isOnIndex: true,
      projectCount: 0,
      hasActiveProject: false,
      scratchEnvironmentId: null,
      scratchPhase: "idle" as const,
    };
    expect(shouldAutoStartScratchLanding(input)).toBe(false);
    expect(isHoldingForAutoScratchLanding(input)).toBe(false);
  });
});
