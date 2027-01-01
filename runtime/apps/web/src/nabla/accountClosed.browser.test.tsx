import "~/index.css";

import {
  DEFAULT_CLIENT_SETTINGS,
  EnvironmentId,
  ProviderDriverKind,
  ProviderInstanceId,
  type NablaEngineClosed,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { collectProviderUsageLimits } from "@nabla-engine/shared/usageLimits";
import { useState } from "react";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

vi.mock("../hooks/useNowMinute", { spy: true });

import { render } from "../../test/render";
import { usageLimitsBannerItem } from "../components/chat/ComposerUsageLimits";
import { ProviderModelPicker } from "../components/chat/ProviderModelPicker";
import { ThreadDetailsUsage } from "../components/chat/ThreadDetailsUsage";
import { TooltipProvider } from "../components/ui/tooltip";
import { useNowMinute } from "../hooks/useNowMinute";
import { __setClientSettingsForTests } from "../hooks/useSettings";
import { deriveProviderInstanceEntries } from "../providerInstances";
import { AppAtomRegistryProvider } from "../rpc/atomRegistry";
import { setNablaEmbedded } from "./nablaEmbedded";

const NOW_MINUTE = "2027-01-01T10:00";
const NOW = Date.parse(`${NOW_MINUTE}:00Z`);
const RESET_ISO = "2027-01-01T12:30:00.000Z";

const claudePlanId = ProviderInstanceId.make("claudeAgent");
const claudeRefusedId = ProviderInstanceId.make("hub-claude_work");
const codexLimitId = ProviderInstanceId.make("codex");
const openClaudeId = ProviderInstanceId.make("hub-claude_open");

function makeProvider(
  instanceId: ProviderInstanceId,
  driver: string,
  displayName: string,
  modelSlug: string,
  modelName: string,
  extra: {
    readonly closed?: NablaEngineClosed;
    readonly usageLimits?: ServerProvider["usageLimits"];
  } = {},
): ServerProvider {
  return {
    instanceId,
    driver: ProviderDriverKind.make(driver),
    displayName,
    enabled: true,
    installed: true,
    version: "1.0.0",
    status: "ready",
    auth: { status: "authenticated" },
    checkedAt: "2027-01-01T09:55:00.000Z",
    models: [{ slug: modelSlug, name: modelName, isCustom: false, capabilities: null }],
    slashCommands: [],
    skills: [],
    ...(extra.usageLimits ? { usageLimits: extra.usageLimits } : {}),
    ...(extra.closed ? { closed: extra.closed } : {}),
  };
}

it("shows closed account badges and tooltips in the picker, keeps models selectable, and clears live", async () => {
  vi.mocked(useNowMinute).mockReturnValue(NOW_MINUTE);
  setNablaEmbedded(true);
  __setClientSettingsForTests({ ...DEFAULT_CLIENT_SETTINGS, timestampFormat: "24-hour" });
  using _cleanup = {
    [Symbol.dispose]: () => {
      setNablaEmbedded(false);
      __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS);
    },
  };

  const closedProviders = [
    makeProvider(claudePlanId, "claudeAgent", "Claude", "claude-opus-5-6", "Claude Opus 5.6", {
      closed: { why: "refused", until: null, because: "plan" },
    }),
    makeProvider(
      claudeRefusedId,
      "claudeAgent",
      "Claude (work)",
      "claude-sonnet-5-6",
      "Claude Sonnet 5.6",
      {
        closed: { why: "refused", until: null },
      },
    ),
    makeProvider(codexLimitId, "codex", "Codex", "gpt-6-luna", "GPT-6 Luna", {
      closed: { why: "limit", until: RESET_ISO },
    }),
    makeProvider(
      openClaudeId,
      "claudeAgent",
      "Claude (team)",
      "claude-opus-5-6",
      "Claude Opus 5.6",
    ),
  ];
  const openProviders = closedProviders.map(({ closed: _dropped, ...open }) => open);

  const picked: Array<readonly [ProviderInstanceId, string]> = [];

  function Harness({ providers }: { readonly providers: ReadonlyArray<ServerProvider> }) {
    const [active, setActive] = useState({ instanceId: openClaudeId, model: "claude-opus-5-6" });
    const entries = deriveProviderInstanceEntries(providers);
    const options = new Map(entries.map((entry) => [entry.instanceId, entry.models]));
    return (
      <AppAtomRegistryProvider>
        <ProviderModelPicker
          environmentId={null}
          activeInstanceId={active.instanceId}
          model={active.model}
          lockedProvider={null}
          instanceEntries={entries}
          modelOptionsByInstance={options}
          triggerAriaLabel="Choose model"
          onInstanceModelChange={(instanceId, model) => {
            picked.push([instanceId, model]);
            setActive({ instanceId, model });
          }}
        />
      </AppAtomRegistryProvider>
    );
  }

  await using screen = await render(<Harness providers={closedProviders} />);
  await screen.getByRole("button", { name: "Choose model" }).click();

  await expect.element(page.getByText("Plan inactive")).toBeVisible();
  await expect.element(page.getByText("Access refused")).toBeVisible();
  await expect.element(page.getByText("Limit reached")).toBeVisible();

  // Hovering a closed account shows its tooltip with the reason (and reset time for limits).
  const codexButton = page.getByRole("button", { name: /Codex.*Limit reached/ });
  await userEvent.hover(codexButton);
  await expect.element(page.getByText(/Codex: Limit reached · Resets in 2h 30m/)).toBeVisible();

  // A person can still pick a model on a closed account (D906).
  const planButton = page.getByRole("button", { name: /Claude.*Plan inactive/ });
  await planButton.click();
  await page.getByRole("option", { name: /Claude Opus 5\.6/ }).click();
  expect(picked).toEqual([[claudePlanId, "claude-opus-5-6"]]);

  // Once the account reopens, the closed badges vanish without a reload.
  await screen.rerender(<Harness providers={openProviders} />);
  await screen.getByRole("button", { name: "Choose model" }).click();
  expect(page.getByText("Plan inactive").elements()).toHaveLength(0);
  expect(page.getByText("Access refused").elements()).toHaveLength(0);
  expect(page.getByText("Limit reached").elements()).toHaveLength(0);
});

it("shows closed states and probeFailed notice in ThreadDetailsUsage, hides unsupported, and clears live", async () => {
  vi.mocked(useNowMinute).mockReturnValue(NOW_MINUTE);
  __setClientSettingsForTests({ ...DEFAULT_CLIENT_SETTINGS, timestampFormat: "24-hour" });
  using _cleanup = {
    [Symbol.dispose]: () => __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS),
  };

  const probeFailed: ServerProvider["usageLimits"] = {
    checkedAt: "2027-01-01T09:55:00.000Z",
    windows: [],
    unavailable: { reason: "probeFailed" },
  };
  const unsupported: ServerProvider["usageLimits"] = {
    checkedAt: "2027-01-01T09:55:00.000Z",
    windows: [],
    unavailable: { reason: "unsupported" },
  };
  const readable: ServerProvider["usageLimits"] = {
    checkedAt: "2027-01-01T09:55:00.000Z",
    windows: [{ id: "five_hour", kind: "session", label: "5-hour", usedPercent: 40 }],
  };

  function UsageView({ provider }: { readonly provider: ServerProvider }) {
    return (
      <TooltipProvider delay={0}>
        <ThreadDetailsUsage
          providerInstanceId={provider.instanceId}
          providers={[provider]}
          sources={[]}
        />
      </TooltipProvider>
    );
  }

  const planClosed = makeProvider(
    claudePlanId,
    "claudeAgent",
    "Claude",
    "claude-opus-5-6",
    "Claude Opus 5.6",
    {
      closed: { why: "refused", until: null, because: "plan" },
      usageLimits: probeFailed,
    },
  );
  await using screen = await render(<UsageView provider={planClosed} />);
  await expect.element(page.getByText("Plan inactive")).toBeVisible();

  await screen.rerender(
    <UsageView
      provider={makeProvider(
        claudePlanId,
        "claudeAgent",
        "Claude",
        "claude-opus-5-6",
        "Claude Opus 5.6",
        {
          closed: { why: "refused", until: null },
          usageLimits: probeFailed,
        },
      )}
    />,
  );
  await expect.element(page.getByText("Access refused")).toBeVisible();

  await screen.rerender(
    <UsageView
      provider={makeProvider(codexLimitId, "codex", "Codex", "gpt-6-luna", "GPT-6 Luna", {
        closed: { why: "limit", until: RESET_ISO },
        usageLimits: probeFailed,
      })}
    />,
  );
  await expect.element(page.getByText("Limit reached")).toBeVisible();
  await userEvent.hover(page.getByText("Limit reached"));
  await expect.element(page.getByText(/Resets in 2h 30m/)).toBeVisible();

  // Open account with probeFailed shows the quiet limitsNotice line.
  await screen.rerender(
    <UsageView
      provider={makeProvider(
        claudePlanId,
        "claudeAgent",
        "Claude",
        "claude-opus-5-6",
        "Claude Opus 5.6",
        {
          usageLimits: probeFailed,
        },
      )}
    />,
  );
  await expect.element(page.getByText("Could not read limits.")).toBeVisible();
  expect(page.getByText("Plan inactive").elements()).toHaveLength(0);

  // Open account with unsupported renders nothing.
  await screen.rerender(
    <UsageView
      provider={makeProvider(
        claudePlanId,
        "claudeAgent",
        "Claude",
        "claude-opus-5-6",
        "Claude Opus 5.6",
        {
          usageLimits: unsupported,
        },
      )}
    />,
  );
  expect(page.getByRole("region", { name: "Usage limits" }).elements()).toHaveLength(0);

  // Live reopen to readable windows clears closed text and shows the window bar.
  await screen.rerender(
    <UsageView
      provider={makeProvider(
        claudePlanId,
        "claudeAgent",
        "Claude",
        "claude-opus-5-6",
        "Claude Opus 5.6",
        {
          usageLimits: readable,
        },
      )}
    />,
  );
  await expect.element(page.getByText("60%")).toBeVisible();
  expect(page.getByText("Could not read limits.").elements()).toHaveLength(0);
});

it("uses the same closed account words in ComposerUsageLimits", async () => {
  __setClientSettingsForTests({ ...DEFAULT_CLIENT_SETTINGS, timestampFormat: "24-hour" });
  using _cleanup = {
    [Symbol.dispose]: () => __setClientSettingsForTests(DEFAULT_CLIENT_SETTINGS),
  };

  const probeFailed: ServerProvider["usageLimits"] = {
    checkedAt: "2027-01-01T09:55:00.000Z",
    windows: [],
    unavailable: { reason: "probeFailed" },
  };
  const renderBanner = (closed: NablaEngineClosed) => {
    const providers = [
      makeProvider(claudePlanId, "claudeAgent", "Claude", "claude-opus-5-6", "Claude Opus 5.6", {
        closed,
        usageLimits: probeFailed,
      }),
    ];
    const report = collectProviderUsageLimits(claudePlanId, providers, [], NOW)!;
    return usageLimitsBannerItem(
      "usage-test",
      report,
      EnvironmentId.make("env-1"),
      () => {},
      providers,
    );
  };

  const planItem = renderBanner({ why: "refused", until: null, because: "plan" });
  await using screen = await render(<>{planItem.children}</>);
  await expect.element(page.getByText("Plan inactive")).toBeVisible();
  expect(page.getByText("Could not read limits.").elements()).toHaveLength(0);

  const refusedItem = renderBanner({ why: "refused", until: null });
  await screen.rerender(<>{refusedItem.children}</>);
  await expect.element(page.getByText("Access refused")).toBeVisible();

  const limitItem = renderBanner({ why: "limit", until: RESET_ISO });
  await screen.rerender(<>{limitItem.children}</>);
  await expect.element(page.getByText(/Limit reached · Resets in 2h 30m/)).toBeVisible();
});
