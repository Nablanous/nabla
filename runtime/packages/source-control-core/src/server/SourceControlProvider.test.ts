import { assert, it } from "@effect/vitest";

import {
  repositoryPathFromRemoteUrl,
  transportSafeSourceControlErrorValue,
} from "./SourceControlProvider.ts";

it("removes URL credentials, query parameters, and fragments from error transport values", () => {
  assert.strictEqual(
    transportSafeSourceControlErrorValue(
      "https://user:secret@example.test/org/repo/pull/42?token=secret#discussion",
    ),
    "https://example.test/org/repo/pull/42",
  );
});

it.each([
  ["git@github.com:Example-Org/nabla-engine.git", "Example-Org/nabla-engine"],
  ["github.com:Example-Org/nabla-engine.git", "Example-Org/nabla-engine"],
  ["gitlab.com:Example-Org/platform/nabla-engine", "Example-Org/platform/nabla-engine"],
  ["https://github.com/Example-Org/nabla-engine.git", "Example-Org/nabla-engine"],
  ["https://github.com/Example-Org/nabla-engine.git?view=compact", "Example-Org/nabla-engine"],
  ["https://github.com/Example-Org/nabla-engine.git#section", "Example-Org/nabla-engine"],
  ["C:/repos/nabla-engine", null],
])("reads the repository path of %s", (remoteUrl, expected) => {
  assert.strictEqual(repositoryPathFromRemoteUrl(remoteUrl), expected);
});
