import * as S from "effect/Schema";
import { expect, it } from "vite-plus/test";
import { EngineActions } from "./engineActions.ts";

it("accepts 1 to 2,000 tail lines", () => {
  const valid = S.is(EngineActions.ci_logs);
  for (const tailLines of [1, 2000]) expect(valid({ tailLines })).toBe(true);
  for (const tailLines of [0, 1.5, 2001]) expect(valid({ tailLines })).toBe(false);
});
it("supports empty issue arrays, up to 50 labels and 25 assignees", () => {
  const valid = S.is(EngineActions.create_issue);
  const issue = {
    title: "Bug",
    labels: Array.from({ length: 50 }, (_, i) => "label" + i),
    assignees: Array.from({ length: 25 }, (_, i) => "user" + i),
  };
  expect(valid({ title: "Bug", labels: [], assignees: [] })).toBe(true);
  expect(valid(issue)).toBe(true);
  expect(valid({ ...issue, labels: [...issue.labels, "extra"] })).toBe(false);
  expect(valid({ ...issue, assignees: [...issue.assignees, "extra"] })).toBe(false);
});
