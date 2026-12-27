import { describe, expect, it } from "vite-plus/test";

import {
  NABLA_DEFAULT_FRAME_ANCESTORS,
  NABLA_RESIDENT_FRAME_ANCESTORS,
  parseExactShellOrigins,
  parseFrameAncestors,
} from "./nablaIdentity.ts";

describe("parseFrameAncestors", () => {
  it("defaults to the Nabla frontend's loopback origins when unset", () => {
    expect(parseFrameAncestors(undefined)).toEqual([
      "http://127.0.0.1:5273",
      "http://localhost:5273",
    ]);
    expect(parseFrameAncestors(NABLA_DEFAULT_FRAME_ANCESTORS)).toEqual(
      parseFrameAncestors(undefined),
    );
  });

  it("names the resident Nabla web's loopback origins apart from the default", () => {
    expect(parseFrameAncestors(NABLA_RESIDENT_FRAME_ANCESTORS)).toEqual([
      "http://127.0.0.1:5173",
      "http://localhost:5173",
    ]);
  });

  it("denies every origin when a set value names none", () => {
    expect(parseFrameAncestors("")).toEqual([]);
    expect(parseFrameAncestors("   ")).toEqual([]);
  });

  it("keeps only plain http(s) origins, normalized and deduplicated", () => {
    expect(
      parseFrameAncestors(
        [
          "HTTP://LOCALHOST:5273/",
          "http://localhost:5273",
          "https://nabla.example:8443",
          "http://[::1]:5273",
          "'self'",
          "*",
          "file:///etc",
          "javascript:alert(1)",
          "http://user:pass@127.0.0.1:5273",
          "http://127.0.0.1:5273/path",
          "http://127.0.0.1:5273?x=1",
          "http:127.0.0.1:5273",
        ].join("\n"),
      ),
    ).toEqual(["http://localhost:5273", "https://nabla.example:8443", "http://[::1]:5273"]);
  });
});

describe("parseExactShellOrigins", () => {
  it("keeps exact origins only: no wildcard host, no default for an empty list", () => {
    expect(parseExactShellOrigins("")).toEqual([]);
    expect(parseExactShellOrigins("  ")).toEqual([]);
    expect(parseExactShellOrigins("'none'")).toEqual([]);
    expect(
      parseExactShellOrigins(
        [
          "http://127.0.0.1:5274",
          "http://*.example.com",
          "https://*:443",
          "http://*",
          "http://127.0.0.1:*",
          "*",
          "HTTP://LocalHost:5274/",
        ].join(" "),
      ),
    ).toEqual(["http://127.0.0.1:5274", "http://localhost:5274"]);
  });
});
