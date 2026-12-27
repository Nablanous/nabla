import { describe, expect, it } from "vite-plus/test";

import { isServeFastPathArgs } from "./serveFastPath.ts";

describe("isServeFastPathArgs", () => {
  it.each([
    [[]],
    [["--base-dir", "C:\\Nabla", "--host", "127.0.0.1", "--port", "51234", "--exit-on-stdin-eof"]],
    [["--base-dir", "/home/me/.nabla", "--port", "51234", "--lan", "--exit-on-stdin-eof"]],
    [["--base-dir=/srv/nabla", "--port=0", "--no-browser", "--log-ws-events"]],
    [["--tailscale-serve", "--tailscale-serve-port", "8443", "--bootstrap-fd", "3"]],
  ])("takes the fast path for %j", (args) => {
    expect(isServeFastPathArgs(args)).toBe(true);
  });

  it.each([
    [["--help"]],
    [["-h"]],
    [["--version"]],
    [["-v"]],
    [["--port", "51234", "--help"]],
    [["--log-level", "debug"]],
    [["--mode", "desktop"]],
    [["./my-project"]],
    [["--unknown"]],
    [["--port", "abc"]],
    [["--port"]],
    [["--base-dir", "--port", "1"]],
    [["--host="]],
    [["--lan=true"]],
    [["--port", "1", "--port", "2"]],
  ])("leaves %j to the full CLI", (args) => {
    expect(isServeFastPathArgs(args)).toBe(false);
  });
});
