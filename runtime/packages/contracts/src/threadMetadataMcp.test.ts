import { assert, describe, it } from "@effect/vitest";
import * as Schema from "effect/Schema";

import { ThreadMetadataMcpUpdateInput } from "./threadMetadataMcp.ts";

const decodeUpdate = Schema.decodeUnknownSync(ThreadMetadataMcpUpdateInput);

describe("ThreadMetadataMcpUpdateInput", () => {
  it("rejects malformed client request ids without normalizing valid keys", () => {
    const validKey = "metadata-\ud83d\ude80-1";
    assert.equal(
      decodeUpdate({ action: "regenerate_title", clientRequestId: validKey }).clientRequestId,
      validKey,
    );
    assert.throws(() =>
      decodeUpdate({ action: "regenerate_title", clientRequestId: "metadata-\ud800" }),
    );
    assert.throws(() =>
      decodeUpdate({ action: "regenerate_title", clientRequestId: "metadata-\udc00" }),
    );
  });

  it("validates set_project requires projectId and forbids title", () => {
    const valid = decodeUpdate({ action: "set_project", projectId: "project-chi" });
    assert.equal(valid.action, "set_project");
    assert.equal(valid.projectId, "project-chi");
    assert.throws(() => decodeUpdate({ action: "set_project" }));
    assert.throws(() =>
      decodeUpdate({ action: "set_project", projectId: "project-chi", title: "Nope" }),
    );
    assert.throws(() =>
      decodeUpdate({ action: "rename", title: "Renamed", projectId: "project-chi" }),
    );
    assert.throws(() => decodeUpdate({ action: "regenerate_title", projectId: "project-chi" }));
  });
});
