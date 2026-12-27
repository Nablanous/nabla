// @effect-diagnostics nodeBuiltinImport:off - reads the case table Core's tests also read.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { describe, expect, it } from "vite-plus/test";

import {
  type Json,
  JsonNumber,
  inspectLabsEndpointList,
  judgeLabsDescriptor,
  parseStrictJson,
  readLabsEndpointList,
} from "./labsEndpointJudge.ts";

type Line = { readonly [key: string]: Json };

// Split on "\n" only: case text holds U+2028, which other line splitters break on.
const lines = NodeFS.readFileSync(
  NodePath.join(import.meta.dirname, "labsEndpointCases.ndjson"),
  "utf8",
)
  .split("\n")
  .filter((line) => line.length > 0)
  .map((line) => parseStrictJson(line) as Line);

const meta = lines.find((line) => line.kind === "meta");
const labsPort = meta?.labs_port instanceof JsonNumber ? Number(meta.labs_port.source) : 0;
const descriptorCases = lines
  .filter((line) => line.kind === "descriptor")
  .map((line) => ({
    name: String(line.name),
    doc: line.doc ?? null,
    reasons: line.reasons,
    labsOrigin: typeof line.labs_origin === "string" ? line.labs_origin : labsPort,
  }));
const bodyCases = lines
  .filter((line) => line.kind === "body")
  .map((line) => ({ name: String(line.name), text: String(line.text), readable: line.readable }));

describe("judgeLabsDescriptor", () => {
  it.each(descriptorCases)("$name", ({ doc, reasons, labsOrigin }) => {
    expect(judgeLabsDescriptor(doc, labsOrigin).reasons).toEqual(reasons);
  });
});

describe("readLabsEndpointList", () => {
  it.each(bodyCases)("$name", ({ text, readable }) => {
    expect(readLabsEndpointList(new TextEncoder().encode(text), labsPort) !== null).toBe(readable);
  });

  it("refuses bytes that are not UTF-8", () => {
    expect(readLabsEndpointList(new Uint8Array([0xff, 0xfe, 0x5b, 0x5d]), labsPort)).toBeNull();
  });
});

describe("inspectLabsEndpointList", () => {
  it("retains failing Labs descriptors for reconnect with sanitized non-key display labels while keeping passing endpoints intact", () => {
    const rawSoundDoc = NodeFS.readFileSync(
      NodePath.join(import.meta.dirname, "labsEndpointCases.ndjson"),
      "utf8",
    )
      .split("\n")
      .filter((line) => line.length > 0)
      .map((line) => JSON.parse(line) as { readonly name?: string; readonly doc?: unknown })
      .find((entry) => entry.name === "sound")?.doc;
    expect(rawSoundDoc).toBeDefined();

    const failingBadUrl = {
      alias: "legacy-cad-model",
      endpoint_id: "ep_3333333333333333",
      revision: 2,
      model_name: "legacy-cad-model@r2",
      base_url: "https://remote.example/v1",
      open_url: "http://127.0.0.1:47600/publish/ep_3333333333333333",
    };
    const failingKeyOnly = {
      alias: "Model labs:ep_4444444444444444@r1",
      endpoint_id: "ep_4444444444444444",
      model_name: "labs:ep_4444444444444444@r1",
      open_url: "https://evil.example/publish",
    };
    const failingNonAliasText = {
      alias: "Arbitrary Error Description",
      endpoint_id: "ep_5555555555555555",
      model_name: "not a valid alias",
    };
    const payload = new TextEncoder().encode(
      JSON.stringify([rawSoundDoc, failingBadUrl, failingKeyOnly, failingNonAliasText]),
    );

    const inspected = inspectLabsEndpointList(payload, labsPort);
    expect(inspected).not.toBeNull();
    expect(inspected).toHaveLength(4);

    expect(inspected![0]!.reasons).toEqual([]);
    expect(inspected![0]!.endpoint).not.toBeNull();

    expect(inspected![1]!.endpoint).toBeNull();
    expect(inspected![1]!.reasons.length).toBeGreaterThan(0);
    expect(inspected![1]!.displayLabel).toBe("legacy-cad-model");
    expect(inspected![1]!.endpointIdHint).toBe("ep_3333333333333333");
    // Descriptor-supplied open_url is never trusted or forwarded as a reconnect destination.
    expect("openUrlHint" in inspected![1]!).toBe(false);

    expect(inspected![2]!.endpoint).toBeNull();
    expect(inspected![2]!.reasons.length).toBeGreaterThan(0);
    expect(inspected![2]!.displayLabel).toBe("Nabla Labs model");
    expect(inspected![2]!.displayLabel).not.toContain("labs:");
    expect(inspected![2]!.displayLabel).not.toContain("ep_");

    expect(inspected![3]!.endpoint).toBeNull();
    expect(inspected![3]!.displayLabel).toBe("Nabla Labs model");
  });

  it.each([
    { title: "Ticket sorter", label: "Ticket sorter" },
    { title: "Ticket\n sorter\u202e", label: "Ticket sorter" },
    { title: "labs:ep_4444444444444444@r1", label: "cad-qwen-4b" },
    { title: null, label: "cad-qwen-4b" },
  ])("names an endpoint by its Labs title $title", ({ title, label }) => {
    const line = NodeFS.readFileSync(
      NodePath.join(import.meta.dirname, "labsEndpointCases.ndjson"),
      "utf8",
    )
      .split("\n")
      .find((text) => text.includes('"name":"sound"') || text.includes('"name": "sound"'))!;
    const { doc } = JSON.parse(line) as { readonly doc: Record<string, unknown> };
    const use = title === null ? null : { kind: "tool", title, summary: null, instructions: null };
    const body = new TextEncoder().encode(JSON.stringify([{ ...doc, use }]));
    const [entry] = inspectLabsEndpointList(body, 47600)!;
    expect(entry!.reasons).toEqual([]);
    expect(entry!.displayLabel).toBe(label);
  });
});
