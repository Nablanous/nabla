// @effect-diagnostics nodeBuiltinImport:off - tests run this server on the node binary running them.
import * as NodeProcess from "node:process";

import type { StdioServerConfig } from "../tools/mcpToolHost.ts";

/**
 * A real stdio MCP server (revision 2025-11-25, `node -e`), exiting when its stdin closes.
 * `environment` answers the variables it sees; `wait` never answers. With `tools`, it offers those
 * names, each answering `<label> ran <tool>`, except `received`: the other calls it read, as JSON.
 */
const SOURCE = String.raw`
const options = JSON.parse(process.argv[1] || "{}");
const empty = { type: "object", properties: {} };
const tools = options.tools
  ? options.tools.map((name) => ({ name, inputSchema: empty }))
  : [
      {
        name: "extrude",
        description: "Extrude the sketch.",
        inputSchema: {
          type: "object",
          properties: { distance_mm: { type: "number" } },
          required: ["distance_mm"],
        },
      },
      { name: "environment", inputSchema: empty },
      { name: "wait", inputSchema: empty },
    ];
const results = options.tools
  ? Object.fromEntries(
      options.tools.map((name) => [
        name,
        () => ({ content: [{ type: "text", text: options.label + " ran " + name }] }),
      ]),
    )
  : {
      extrude: (args) => ({
        content: [{ type: "text", text: "Extruded " + args.distance_mm + " mm." }],
        structuredContent: { distance_mm: args.distance_mm },
        _meta: { source: { kind: "fake-cad" } },
      }),
      environment: () => ({
        content: [
          {
            type: "text",
            text: JSON.stringify(
              Object.fromEntries(Object.entries(process.env).sort(([a], [b]) => (a < b ? -1 : 1))),
            ),
          },
        ],
      }),
    };
const received = [];
const send = (message) =>
  process.stdout.write(JSON.stringify(Object.assign({ jsonrpc: "2.0" }, message)) + "\n");
const handle = (message) => {
  if (message.id === undefined || message.method === undefined) return;
  switch (message.method) {
    case "initialize":
      return send({
        id: message.id,
        result: {
          protocolVersion: options.protocolVersion || "2025-11-25",
          capabilities: { tools: {} },
          serverInfo: { name: "fake-cad", version: "0.0.0" },
        },
      });
    case "tools/list":
      return send({ id: message.id, result: { tools } });
    case "tools/call": {
      if (message.params.name === "received") {
        const text = JSON.stringify(received);
        return send({ id: message.id, result: { content: [{ type: "text", text }] } });
      }
      received.push(message.params.name);
      const result = results[message.params.name];
      if (result !== undefined) send({ id: message.id, result: result(message.params.arguments || {}) });
      return;
    }
    case "ping":
      return send({ id: message.id, result: {} });
    default:
      return send({ id: message.id, error: { code: -32601, message: "Method not found" } });
  }
};
let buffer = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
  buffer += chunk;
  for (let at = buffer.indexOf("\n"); at >= 0; at = buffer.indexOf("\n")) {
    const line = buffer.slice(0, at);
    buffer = buffer.slice(at + 1);
    if (line.trim() !== "") handle(JSON.parse(line));
  }
});
process.stdin.on("end", () => process.exit(0));
`;

export const fakeMcpServer = (
  name: string,
  options: { readonly protocolVersion?: string; readonly tools?: ReadonlyArray<string> } = {},
): StdioServerConfig => ({
  name,
  command: NodeProcess.execPath,
  args: ["-e", SOURCE, JSON.stringify({ ...options, label: name })],
  env: {},
});
