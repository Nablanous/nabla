import type * as NodeOS from "node:os";

import { describe, expect, it } from "@effect/vitest";
import * as NetAddress from "effect/net/NetAddress";

import {
  acceptsPrivateNetworkConnection,
  loopbackUrlHostForAddress,
  resolveHeadlessConnectionString,
  resolveListeningHost,
} from "./startupAccess.ts";

const ipv4 = (address: string, internal = false): NodeOS.NetworkInterfaceInfo => ({
  address,
  netmask: "255.255.255.0",
  family: "IPv4",
  mac: "00:00:00:00:00:00",
  internal,
  cidr: `${address}/24`,
});

const ipv6 = (address: string, internal = false): NodeOS.NetworkInterfaceInfo => ({
  address,
  netmask: "ffff:ffff:ffff:ffff::",
  family: "IPv6",
  mac: "00:00:00:00:00:00",
  internal,
  cidr: `${address}/64`,
  scopeid: 0,
});

it("resolves wildcard hosts to a concrete external interface when one is available", () => {
  const connectionString = resolveHeadlessConnectionString("0.0.0.0", 3773, {
    interfaces: { en0: [ipv4("192.168.1.42")], lo0: [ipv4("127.0.0.1", true)] },
    platform: "linux",
  });

  expect(connectionString).toBe("http://192.168.1.42:3773");
});

it("skips public and container addresses for a private-network listener", () => {
  const interfaces = {
    eth0: [ipv4("203.0.113.7")],
    docker0: [ipv4("172.17.0.1")],
    bridge200: [ipv4("192.168.64.1")],
    eth1: [ipv4("10.0.0.5")],
  };

  expect(resolveHeadlessConnectionString("0.0.0.0", 3773, { interfaces, platform: "linux" })).toBe(
    "http://203.0.113.7:3773",
  );
  expect(
    resolveHeadlessConnectionString("0.0.0.0", 3773, {
      interfaces,
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://10.0.0.5:3773");
  expect(
    resolveHeadlessConnectionString("0.0.0.0", 3773, {
      interfaces: { eth0: [ipv4("203.0.113.7")] },
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://localhost:3773");
});

it("prefers a LAN address over a tailnet one for a private-network pairing URL", () => {
  expect(
    resolveHeadlessConnectionString("0.0.0.0", 3773, {
      interfaces: { tailscale0: [ipv4("100.101.102.103")], en0: [ipv4("192.168.1.42")] },
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://192.168.1.42:3773");
});

it("skips NixOS container and systemd-nspawn veths for a private-network pairing URL", () => {
  expect(
    resolveHeadlessConnectionString("0.0.0.0", 3773, {
      interfaces: { "ve-jellyfin": [ipv4("192.168.53.193")], eth0: [ipv4("192.168.0.18")] },
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://192.168.0.18:3773");
});

it("targets the bound interface when the listener binds a specific address", () => {
  const hostFor = (ip: string) =>
    loopbackUrlHostForAddress(NetAddress.inetAddressFromIpStringUnsafe(ip, 3773));

  expect(hostFor("0.0.0.0")).toBe("127.0.0.1");
  expect(hostFor("::")).toBe("127.0.0.1");
  expect(hostFor("::1")).toBe("[::1]");
  expect(hostFor("127.0.0.1")).toBe("127.0.0.1");
  expect(hostFor("127.0.0.2")).toBe("127.0.0.2");
  expect(hostFor("100.101.102.103")).toBe("100.101.102.103");
});

it("respects IPv4-only vs dual-stack wildcard bindings for IPv6 ULA interfaces", () => {
  const ulaOnlyInterfaces = {
    lo0: [ipv4("127.0.0.1", true), ipv6("::1", true)],
    eth0: [ipv6("fe80::1"), ipv6("fd42::20")],
  };

  // IPv4-only wildcard (`0.0.0.0`, plain `--lan`, Mode 4 IPv4 fallback) must NEVER emit an IPv6 ULA URL.
  expect(
    resolveHeadlessConnectionString("0.0.0.0", 41234, {
      interfaces: ulaOnlyInterfaces,
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://localhost:41234");
  expect(
    resolveHeadlessConnectionString("0.0.0.0", 41234, {
      interfaces: ulaOnlyInterfaces,
      privateNetworkOnly: false,
      platform: "linux",
    }),
  ).toBe("http://localhost:41234");

  // Dual-stack wildcard (`::` / `[::]`) accepts IPv6 and advertises the ULA address.
  expect(
    resolveHeadlessConnectionString("::", 41234, {
      interfaces: ulaOnlyInterfaces,
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://[fd42::20]:41234");
  expect(
    resolveHeadlessConnectionString("[::]", 41234, {
      interfaces: ulaOnlyInterfaces,
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://[fd42::20]:41234");

  // Dual-stack wildcard skips link-local and public IPv6 in privateNetworkOnly mode.
  expect(
    resolveHeadlessConnectionString("::", 41234, {
      interfaces: { eth0: [ipv6("fe80::1"), ipv6("2001:4860:4860::8888")] },
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://localhost:41234");

  // Dual-stack wildcard still prefers private IPv4 when both IPv4 and ULA exist.
  expect(
    resolveHeadlessConnectionString("::", 41234, {
      interfaces: { eth0: [ipv4("192.168.1.42"), ipv6("fd42::20")] },
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://192.168.1.42:41234");

  // Explicit IPv6 address binding preserves that IPv6 address.
  expect(
    resolveHeadlessConnectionString("fd42::20", 41234, {
      interfaces: ulaOnlyInterfaces,
      privateNetworkOnly: true,
      platform: "linux",
    }),
  ).toBe("http://[fd42::20]:41234");

  // Bound socket wildcard address family takes precedence when configured host is wildcard.
  expect(resolveListeningHost({ hostname: "0.0.0.0", port: 41234 }, "::")).toBe("0.0.0.0");
  expect(resolveListeningHost({ hostname: "::", port: 41234 }, "::")).toBe("::");
  expect(resolveListeningHost({ hostname: "127.0.0.1", port: 41234 }, "0.0.0.0")).toBe("0.0.0.0");
  expect(resolveListeningHost({ hostname: "0.0.0.0", port: 41234 }, "192.168.1.5")).toBe(
    "192.168.1.5",
  );
});

describe("acceptsPrivateNetworkConnection", () => {
  const accepts = (localAddress: string | undefined, remoteAddress: string | undefined) =>
    acceptsPrivateNetworkConnection({ localAddress, remoteAddress });

  it("serves loopback, RFC1918, CGNAT, IPv6 ULA, and mapped IPv4 clients", () => {
    expect(accepts("127.0.0.1", "127.0.0.1")).toBe(true);
    expect(accepts("::1", "::1")).toBe(true);
    expect(accepts("::ffff:127.0.0.1", "::ffff:127.0.0.1")).toBe(true);
    expect(accepts("10.0.0.1", "10.0.0.2")).toBe(true);
    expect(accepts("172.16.0.1", "172.31.255.254")).toBe(true);
    expect(accepts("::ffff:192.168.1.20", "::ffff:192.168.1.31")).toBe(true);
    expect(accepts("0:0:0:0:0:ffff:192.168.1.20", "0:0:0:0:0:ffff:10.0.0.5")).toBe(true);
    expect(accepts("100.101.102.103", "100.90.1.2")).toBe(true);
    expect(accepts("::ffff:100.64.0.1", "::ffff:100.127.255.254")).toBe(true);
    expect(accepts("fc00::1", "fd12:3456:789a::2")).toBe(true);
    expect(accepts("fd7a:115c:a1e0::1", "fd7a:115c:a1e0::2")).toBe(true);
  });

  it("closes connections from or to public, link-local, or unspecified addresses", () => {
    // A cloud VM's public address is NATed to a private interface address.
    expect(accepts("172.31.4.10", "203.0.113.7")).toBe(false);
    expect(accepts("203.0.113.7", "192.168.1.31")).toBe(false);
    expect(accepts("fd7a:115c:a1e0::1", "2001:4860:4860::8888")).toBe(false);
    expect(accepts("169.254.10.1", "169.254.10.2")).toBe(false);
    expect(accepts("::ffff:169.254.169.254", "::ffff:10.0.0.5")).toBe(false);
    expect(accepts("fe80::1", "fe80::2")).toBe(false);
    expect(accepts("fd7a:115c:a1e0::1", "fe80::2")).toBe(false);
    expect(accepts("0.0.0.0", "192.168.1.31")).toBe(false);
    expect(accepts("::", "fd7a:115c:a1e0::2")).toBe(false);
    expect(accepts(undefined, "192.168.1.31")).toBe(false);
  });
});
