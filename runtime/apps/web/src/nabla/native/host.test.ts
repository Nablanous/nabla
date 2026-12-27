import { describe, expect, it } from "vite-plus/test";

import { makeTestNablaHost } from "../../../test/nablaHost";
import { fetchEmbedCredential, readEmbedCredential } from "./host";

const PAGE = "http://127.0.0.1:8000";

describe("Nabla's one-time sign-in address", () => {
  it("gives its credential only for Nabla's runtime path on the page's own origin", () => {
    expect(readEmbedCredential("/api/runtime/#token=one-time", PAGE)).toBe("one-time");
    expect(readEmbedCredential("/api/runtime#token=one-time", PAGE)).toBe("one-time");
    expect(readEmbedCredential("/api/runtime/env-1/thread-1#token=one-time", PAGE)).toBe(
      "one-time",
    );
    expect(
      readEmbedCredential("/api/runtime/nabla/settings/chat#token=one-time", "https://pc.ts.net"),
    ).toBe("one-time");
    for (const url of [
      "/api/runtime-evil/#token=one-time",
      "/api/runtimes/#token=one-time",
      "/api/runtime/../api/auth/logout#token=one-time",
      "/api/runtime/%2e%2e/api/auth#token=one-time",
      "//evil.example/api/runtime/#token=one-time",
      "http://evil.example/api/runtime/#token=one-time",
      "/relative/#token=one-time",
      "/api/runtime/?token=one-time",
      "/api/runtime/#token=",
      "/api/runtime/#token=%20%20",
      "/api/runtime/",
    ]) {
      expect(readEmbedCredential(url, PAGE), url).toBeNull();
    }
    for (const value of [null, undefined, 7, {}]) {
      expect(readEmbedCredential(value, PAGE), String(value)).toBeNull();
    }
  });

  it("asks Nabla for a fresh one and refuses an address the chat can't use", async () => {
    const host = makeTestNablaHost({ embed: async () => ({ url: "/api/runtime/#token=fresh" }) });
    await expect(fetchEmbedCredential(host, PAGE)).resolves.toBe("fresh");
    const engineOrigin = makeTestNablaHost({
      embed: async () => ({ url: "http://127.0.0.1:43733/#token=fresh" }),
    });
    await expect(fetchEmbedCredential(engineOrigin, PAGE)).rejects.toThrow(
      "Nabla sent a sign-in address the chat can't use.",
    );
  });
});
