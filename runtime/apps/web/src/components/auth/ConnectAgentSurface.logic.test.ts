import { expect, it } from "vite-plus/test";
import { AuthMcpClientAccess, RuntimeMode } from "@nabla-engine/contracts";

import {
  agentRedirectUrl,
  resolveApprovalDecision,
  resolveMcpAccess,
} from "./ConnectAgentSurface.logic";

it.each(RuntimeMode.literals)("keeps MCP access within the %s policy ceiling", (maxRuntimeMode) => {
  const ceiling = { organization: "Example", maxRuntimeMode };
  expect(resolveMcpAccess("auto", ceiling)).toBe(
    maxRuntimeMode === "full-access" ? "auto" : maxRuntimeMode,
  );
  expect(resolveMcpAccess("read-only", ceiling)).toBe("read-only");
  expect(resolveMcpAccess("approval-required", ceiling)).toBe("approval-required");
});

it("checks a typed code even in a signed-in browser, and approves without one at Read only", () => {
  const signedOut = {
    clientName: "Poke",
    redirectHost: "poke.com",
    environmentHost: "prod-a1.nabla-engine-relay.invalid",
  };
  const details = { ...signedOut, csrfToken: "csrf", oneClickAccess: AuthMcpClientAccess.literals };
  const access = resolveMcpAccess(null, undefined);

  expect(
    resolveApprovalDecision({
      code: " 7K2P9QXR4MZT ",
      access,
      details,
    }),
  ).toEqual({ _tag: "pairing-code", access: "read-only", code: "7K2P9QXR4MZT" });
  expect(resolveApprovalDecision({ code: "auto-q8rz3nwd5ktc", access, details })).toEqual({
    _tag: "pairing-code",
    access: "auto",
    code: "auto-q8rz3nwd5ktc",
  });
  expect(resolveApprovalDecision({ code: "", access, details })).toEqual({
    _tag: "browser-session",
    access: "read-only",
    csrfToken: "csrf",
  });
  expect(resolveApprovalDecision({ code: "", access, details: signedOut })).toBeNull();
});

it("opens only the registered Grok Bot callback and a verified OAuth response", () => {
  const callback = "grokbot://mcp/oauth/callback";
  expect(agentRedirectUrl(callback)).toBe(callback);
  const response = callback + "?code=x&state=s&iss=https%3A%2F%2Fexample.com";
  expect(agentRedirectUrl(response)).toBeNull();
  expect(agentRedirectUrl(response, callback)).toBe(response);
  for (const suffix of ["?", "#", "extra", "/../callback", "?code=x&next=bad", "?code=x#"]) {
    expect(agentRedirectUrl(callback + suffix, callback)).toBeNull();
  }
});

it("follows only https or loopback http redirects to an agent", () => {
  expect(agentRedirectUrl("https://www.cursor.com/cb?code=x")).toBe(
    "https://www.cursor.com/cb?code=x",
  );
  expect(agentRedirectUrl("http://localhost:51234/callback?code=x")).toBe(
    "http://localhost:51234/callback?code=x",
  );
  for (const url of [
    "javascript:alert(document.domain)",
    "data:text/html,hi",
    "http://evil.example/cb",
    "not a url",
  ]) {
    expect(agentRedirectUrl(url), url).toBeNull();
  }
});
