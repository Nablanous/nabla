import { describe, expect, it } from "vite-plus/test";

import { outsideMediaHost, registeredDomain } from "./outsideMedia.logic";

const PAGE = "http://127.0.0.1:5173";

describe("outsideMediaHost", () => {
  it.each([
    ["https://example.com/a.png?q=secret", "example.com"],
    ["//cdn.example.com/a.png", "cdn.example.com"],
    ["http://192.168.0.12:8080/a.png", "192.168.0.12:8080"],
    ["HTTPS://EXAMPLE.com/a.png", "example.com"],
  ])("asks before %s", (uri, host) => {
    expect(outsideMediaHost(uri, PAGE)).toBe(host);
  });

  it.each([
    "data:image/png;base64,AAAA",
    "blob:http://127.0.0.1:5173/7c1",
    `${PAGE}/assets/a.png`,
    "http://localhost:3000/a.png",
    "http://[::1]:3000/a.png",
    "chart.png",
    "https://",
  ])("draws %s at once", (uri) => {
    expect(outsideMediaHost(uri, PAGE)).toBeNull();
  });
});

describe("registeredDomain", () => {
  it.each([
    ["c2VjcmV0.attacker.example", "attacker.example"],
    ["a.b.c.docs.example.com", "example.com"],
    ["example.com", "example.com"],
    ["news.example.co.kr", "example.co.kr"],
    ["example.co.kr", "example.co.kr"],
    ["www.example.kr", "example.kr"],
    ["93.184.216.34", "93.184.216.34"],
    ["[::ffff:93.184.216.34]", "[::ffff:93.184.216.34]"],
    ["localhost", "localhost"],
  ])("asks for the icon of %s as %s", (host, domain) => {
    expect(registeredDomain(host)).toBe(domain);
  });
});
