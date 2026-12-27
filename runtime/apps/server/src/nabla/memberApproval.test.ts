import { expect, it } from "@effect/vitest";
import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";

import { memberApproval } from "./memberApproval.ts";

type Approval = Extract<OrchestrationV2TurnItem, { readonly type: "approval_request" }>;
const asks = (item: Partial<Approval>) =>
  memberApproval({ type: "approval_request", ...item } as Approval);

it("gives a lead the whole command its member waits for, line by line", () => {
  const command = [
    "cd site",
    ...Array.from({ length: 60 }, (_, at) => `pytest tests/test_${at}.py`),
    "rm -rf build",
  ].join("\n");
  expect(
    asks({ prompt: `  ${command}\n`, reason: "Run the\n  slow tests", appName: " Terminal " }),
  ).toEqual({ detail: command, reason: "Run the slow tests", appName: "Terminal" });
});

it("marks what it cuts and leaves out what the member did not say", () => {
  const { detail } = asks({ prompt: "x".repeat(4_001) });
  expect([detail?.length, detail?.at(-1)]).toEqual([4_000, "…"]);
  expect(asks({ prompt: "  ", reason: "" })).toEqual({});
  expect(memberApproval(undefined)).toEqual({});
});
