import type { NablaBuildStep } from "@nabla-engine/contracts";

/** A planned workflow's steps, each with what it waits for: the step before it unless it says. */
export const stepsInOrder = (steps: ReadonlyArray<NablaBuildStep>) =>
  steps.map((step, index) => {
    const before = steps[index - 1];
    const after = step.after ?? (before === undefined ? [] : [before.id]);
    const gated = after.length === 1 && steps.some((s) => s.id === after[0] && s.decision);
    return { ...step, after, ...(gated && !step.when ? { when: "yes" as const } : {}) };
  });
