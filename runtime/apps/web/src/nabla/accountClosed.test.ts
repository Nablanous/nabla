import { expect, it } from "vite-plus/test";

import { activeClosed, describeAccountClosed } from "./accountClosed";

const NOW = Date.parse("2027-01-01T10:00:00.000Z");

it("drops closed state once its reset timestamp has passed", () => {
  expect(activeClosed(undefined, NOW)).toBeNull();
  expect(activeClosed({ why: "refused", until: null, because: "plan" }, NOW)).toEqual({
    why: "refused",
    until: null,
    because: "plan",
  });
  expect(activeClosed({ why: "limit", until: "2027-01-01T10:00:00.000Z" }, NOW)).toBeNull();
  expect(activeClosed({ why: "limit", until: "2027-01-01T09:59:59.000Z" }, NOW)).toBeNull();
  expect(activeClosed({ why: "limit", until: "2027-01-01T10:00:01.000Z" }, NOW)).toEqual({
    why: "limit",
    until: "2027-01-01T10:00:01.000Z",
  });
});

it("formats plan, refusal, and limit copy consistently", () => {
  expect(
    describeAccountClosed({ why: "refused", until: null, because: "plan" }, "24-hour", NOW),
  ).toEqual({
    kind: "plan",
    label: "Plan inactive",
    tone: "error",
    resetText: null,
    summary: "Plan inactive",
  });
  expect(describeAccountClosed({ why: "refused", until: null }, "24-hour", NOW)).toEqual({
    kind: "refused",
    label: "Access refused",
    tone: "error",
    resetText: null,
    summary: "Access refused",
  });
  expect(describeAccountClosed({ why: "limit", until: null }, "24-hour", NOW)).toEqual({
    kind: "limit",
    label: "Limit reached",
    tone: "warning",
    resetText: null,
    summary: "Limit reached",
  });
  const timedLimit = describeAccountClosed(
    { why: "limit", until: "2027-01-01T12:30:00.000Z" },
    "24-hour",
    NOW,
  );
  expect(timedLimit.kind).toBe("limit");
  expect(timedLimit.label).toBe("Limit reached");
  expect(timedLimit.tone).toBe("warning");
  expect(timedLimit.resetText).toMatch(/^Resets in 2h 30m · /);
  expect(timedLimit.summary).toBe(`Limit reached · ${timedLimit.resetText}`);
});
