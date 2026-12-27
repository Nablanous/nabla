import * as Schema from "effect/Schema";
import { describe, expect, it } from "vite-plus/test";

import { parseEngineProjectFile, EngineProjectFileFromJson } from "./engineProjectFile.ts";

const decodeJson = Schema.decodeUnknownSync(EngineProjectFileFromJson);

describe("EngineProjectFileFromJson", () => {
  it("decodes lenient JSONC with comments and trailing commas", () => {
    const decoded = decodeJson(`{
      // team scripts
      "iconPath": "assets/logo.svg",
      "scripts": [
        { "name": "Dev", "command": "pnpm dev", "stopOnSettle": true, },
      ],
    }`);

    expect(decoded.iconPath).toBe("assets/logo.svg");
    expect(decoded.scripts?.[0]).toEqual({ name: "Dev", command: "pnpm dev", stopOnSettle: true });
  });
});

describe("parseEngineProjectFile", () => {
  it("reads project defaults from JSONC with a URL in a block comment", () => {
    expect(
      parseEngineProjectFile(`{
        /* See https://nabla-engine.invalid/schema/nabla-project.json */
        "defaultThreadEnvMode": "worktree"
      }`),
    ).toEqual({ defaultThreadEnvMode: "worktree" });
  });
});
