import { assert, describe, it } from "@effect/vitest";

import {
  ANY_TOOL,
  makeToolPairMap,
  type ServerTools,
  type ToolPolicy,
  toolCatalog,
} from "./ToolHost.ts";

const inspectSchema = { type: "object", properties: {} };

const server = (name: string, ...tools: ReadonlyArray<string>): ServerTools => ({
  server: name,
  tools: tools.map((tool) => ({ name: tool, inputSchema: inspectSchema })),
});

/** The model names offered, each with the one pair it runs. */
const offered = (servers: ReadonlyArray<ServerTools>, policy: ToolPolicy = {}) =>
  toolCatalog(servers, policy).tools.map(
    (tool) => `${tool.modelName} -> ${tool.server}/${tool.tool}`,
  );

describe("tool catalog and policy", () => {
  it("hides every tool on a model name that two pairs share", () => {
    const servers = [
      // `cad___inspect` twice.
      server("cad_", "inspect"),
      // `cad__part__inspect` twice.
      server("cad", "_inspect", "part__inspect", "extrude"),
      server("cad__part", "inspect"),
      // A separator in a server name is fine on its own.
      server("sketch__v2", "draw"),
    ];
    const catalog = toolCatalog(servers, {});
    assert.deepStrictEqual(offered(servers), [
      "cad__extrude -> cad/extrude",
      "sketch__v2__draw -> sketch__v2/draw",
    ]);
    assert.deepStrictEqual(catalog.collisions, [
      {
        modelName: "cad___inspect",
        tools: [
          { server: "cad_", tool: "inspect" },
          { server: "cad", tool: "_inspect" },
        ],
      },
      {
        modelName: "cad__part__inspect",
        tools: [
          { server: "cad", tool: "part__inspect" },
          { server: "cad__part", tool: "inspect" },
        ],
      },
    ]);
    // Names made equal by the function-name rules collide the same way.
    assert.deepStrictEqual(offered([server("cad", "a.b", "a_b")]), []);
  });

  it("keeps pairs apart whatever characters their names hold", () => {
    const pairs = makeToolPairMap<string>();
    // Each of these would join another into one string under some separator.
    const refs = ["\u0000", "__", ".", "/", "\n"].flatMap((separator) => [
      { server: "cad", tool: `x${separator}y` },
      { server: `cad${separator}x`, tool: "y" },
    ]);
    for (const [index, ref] of refs.entries()) pairs.set(ref, `value ${index}`);
    assert.deepStrictEqual(
      refs.map((ref) => pairs.get(ref)),
      refs.map((_, index) => `value ${index}`),
    );
    assert.isFalse(pairs.has({ server: "cad", tool: "y" }));
    assert.isUndefined(pairs.get({ server: "cadx", tool: "y" }));
  });

  it("hides a tool whose name holds a control character, and says which", () => {
    const servers = [server("cad", "extrude", "ex\u0007trude", "fil\u009flet")];
    assert.deepStrictEqual(offered(servers), ["cad__extrude -> cad/extrude"]);
    assert.deepStrictEqual(toolCatalog(servers, {}).hidden, [
      { server: "cad", tool: "ex\u0007trude" },
      { server: "cad", tool: "fil\u009flet" },
    ]);
  });

  it("applies allow and deny to exact pairs, and checks names after the policy", () => {
    const servers = [server("cad", "extrude", "fillet"), server("cad_", "extrude")];
    assert.deepStrictEqual(offered(servers, { deny: [{ server: "cad", tool: "extrude" }] }), [
      "cad__fillet -> cad/fillet",
      "cad___extrude -> cad_/extrude",
    ]);
    assert.deepStrictEqual(offered(servers, { deny: [{ server: "cad", tool: ANY_TOOL }] }), [
      "cad___extrude -> cad_/extrude",
    ]);
    assert.deepStrictEqual(offered(servers, { allow: [{ server: "cad_", tool: "extrude" }] }), [
      "cad___extrude -> cad_/extrude",
    ]);
    // A tool the policy hides cannot collide: the other pair keeps the name, mapped to itself only.
    const colliding = [server("cad_", "inspect"), server("cad", "_inspect")];
    assert.deepStrictEqual(offered(colliding), []);
    assert.deepStrictEqual(offered(colliding, { deny: [{ server: "cad", tool: "_inspect" }] }), [
      "cad___inspect -> cad_/inspect",
    ]);
  });
});
