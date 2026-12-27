import { ProjectId, SourceControlProviderKind } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { pullRequestSyncKey } from "./pullRequestSyncKey.ts";

describe("pullRequestSyncKey", () => {
  const reference = { projectId: ProjectId.make("project"), repository: "acme/web", number: 7 };
  const key = { host: "github.com", repository: "acme/web", number: 7 };

  it("takes the host of the project's repository for a reference without one", () => {
    const identity = {
      canonicalKey: "github.com/acme/web",
      provider: SourceControlProviderKind.make("github"),
      name: "web",
      displayName: "acme/web",
      locator: {
        source: "git-remote" as const,
        remoteName: "origin",
        remoteUrl: "https://github.com/acme/web",
      },
    };
    expect(pullRequestSyncKey(reference, identity)).toEqual(key);
    expect(pullRequestSyncKey({ ...reference, host: "github.example.com" }, identity)).toEqual({
      ...key,
      host: "github.example.com",
    });
  });
  it("needs no checkout for a complete reference", () => {
    expect(pullRequestSyncKey({ ...reference, host: "github.com" })).toEqual(key);
    expect(pullRequestSyncKey(reference)).toBeNull();
  });
});
