import { ProviderDriverKind } from "@nabla-engine/contracts";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vite-plus/test";

import { HarnessLogo, hasHarnessLogo } from "~/nabla/harnessLogos";
import {
  hasProviderLogo,
  ProviderInstanceIcon,
  resolveProviderInstanceAcpRegistryIconUrl,
} from "./ProviderInstanceIcon";

describe("provider logos", () => {
  it("knows the drivers with a logo from those drawn as initials or a tile", () => {
    const known = (kind: string) => hasProviderLogo(ProviderDriverKind.make(kind));
    // Built in, and brought by a provider package.
    expect(["claudeAgent", "codex", "opencode"].map(known)).toEqual([true, true, true]);
    expect(["openaiCompatible", "someday"].map(known)).toEqual([false, false]);
  });
});

describe("hasHarnessLogo", () => {
  it("draws only a harness the app has a logo for", () => {
    expect(hasHarnessLogo("nabla-harness:dsh")).toBe(true);
    for (const iconUrl of [
      "nabla-harness:someday",
      "nabla-harness:constructor",
      "https://cdn.agentclientprotocol.com/registry/icons/kilo.svg",
      null,
      undefined,
    ]) {
      expect(hasHarnessLogo(iconUrl)).toBe(false);
    }
  });
});

describe("ProviderInstanceIcon", () => {
  it("draws a harness's own logo in place of the ACP mark", () => {
    const drawn = (acpRegistryIconUrl: string | undefined) =>
      renderToStaticMarkup(
        createElement(ProviderInstanceIcon, {
          driverKind: ProviderDriverKind.make("acpRegistry"),
          displayName: "DeepSeek",
          acpRegistryIconUrl,
        }),
      );
    const logo = createElement(HarnessLogo, { iconUrl: "nabla-harness:dsh" });
    const shape = /<path d="[^"]+"/u.exec(renderToStaticMarkup(logo))![0];
    expect(drawn("nabla-harness:dsh")).toContain(shape);
    expect(drawn("nabla-harness:someday")).not.toContain(shape);
    expect(drawn(undefined)).not.toContain(shape);
  });
});

describe("resolveProviderInstanceAcpRegistryIconUrl", () => {
  it("uses allowlisted catalog metadata and rejects untrusted overrides", () => {
    expect(
      resolveProviderInstanceAcpRegistryIconUrl({
        driverKind: ProviderDriverKind.make("acpRegistry"),
        agentId: "kilo",
        iconUrl: "https://cdn.agentclientprotocol.com/registry/icons/kilo.svg",
      }),
    ).toBe("https://cdn.agentclientprotocol.com/registry/icons/kilo.svg");
    expect(
      resolveProviderInstanceAcpRegistryIconUrl({
        driverKind: ProviderDriverKind.make("acpRegistry"),
        agentId: "generic-agent",
        iconUrl: "https://example.com/not-official.svg",
      }),
    ).toBe("https://cdn.agentclientprotocol.com/registry/v1/latest/generic-agent.svg");
  });
});
