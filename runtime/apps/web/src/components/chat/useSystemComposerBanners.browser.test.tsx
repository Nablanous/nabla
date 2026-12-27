import {
  AVAILABLE_CONNECTION_STATE,
  BearerConnectionTarget,
  ConnectionBlockedError,
  ConnectionTransientError,
  presentConnectionState,
  type SupervisorConnectionState,
} from "@nabla-engine/client-runtime/connection";
import { EnvironmentId } from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import { AsyncResult, Atom } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

import { environmentCatalog } from "~/connection/catalog";
import { AppAtomRegistryProvider } from "~/rpc/atomRegistry";
import type { EnvironmentPresentation } from "~/state/environments";
import { act, fakeTimers, render } from "../../../test/render";
import { ENVIRONMENT_RECONNECT_WARNING_GRACE_MS } from "../ChatView.logic";
import { ComposerBannerStack } from "./ComposerBannerStack";
import { useSystemComposerBanners } from "./useSystemComposerBanners";

const environmentId = EnvironmentId.make("environment-desk");
const label = "Desk";

function Banners({ state }: { readonly state: SupervisorConnectionState }) {
  const connection = presentConnectionState(state);
  const environment: EnvironmentPresentation = {
    environmentId,
    label,
    displayUrl: null,
    relayManaged: false,
    entry: {
      target: new BearerConnectionTarget({ environmentId, label, connectionId: "desk" }),
      profile: Option.none(),
      enabled: true,
    },
    connection,
    serverConfig: null,
  };
  const items = useSystemComposerBanners({
    activeEnvironment: environment,
    activeEnvironmentUnavailable: true,
    activeEnvironmentUnavailableState: { environmentId, label, connection },
    activeThreadEnvironmentId: environmentId,
    serverConfig: null,
    hasMultipleRegisteredEnvironments: false,
    automaticEnvironment: false,
    autoUpdateEnvironments: [],
  });
  return <ComposerBannerStack items={items} />;
}

it.each([
  {
    phase: "backoff",
    lastFailure: new ConnectionTransientError({
      reason: "approval-pending",
      detail: "Approve this device on Desk. It shows code K7QM-2XFD.",
    }),
    line: "Approve this device on Desk. It shows code K7QM-2XFD.",
    action: "Retry now",
  },
  {
    phase: "backoff",
    lastFailure: new ConnectionTransientError({
      reason: "timeout",
      detail: "Timed out after 10000ms opening wss://desk.example/ws",
    }),
    line: "Nabla on Desk did not answer",
    action: "Retry now",
  },
  {
    phase: "blocked",
    lastFailure: new ConnectionBlockedError({
      reason: "authentication",
      detail: "The environment rejected the saved credential (401).",
    }),
    line: "Nabla on Desk did not accept this device",
    action: "Reconnect",
  },
  {
    phase: "blocked",
    lastFailure: new ConnectionBlockedError({
      reason: "unsupported",
      detail: "This client requires a newer server. Update Nabla on Desk to connect.",
    }),
    line: "This client requires a newer server. Update Nabla on Desk to connect.",
    action: "Reconnect",
  },
] as const)("says only $line above the composer", async ({ phase, lastFailure, line, action }) => {
  using _timers = fakeTimers();
  const state = { ...AVAILABLE_CONNECTION_STATE, phase, lastFailure };
  using _connection = vi
    .spyOn(environmentCatalog, "stateAtom")
    .mockReturnValue(
      Atom.make(AsyncResult.success(state)) as unknown as ReturnType<
        typeof environmentCatalog.stateAtom
      >,
    );
  await using screen = await render(
    <AppAtomRegistryProvider>
      <Banners state={state} />
    </AppAtomRegistryProvider>,
  );
  await act(() => vi.advanceTimersByTime(ENVIRONMENT_RECONNECT_WARNING_GRACE_MS));
  // Assert synchronously: expect.element polls on timers these tests fake.
  expect(screen.getByRole("alert").element().textContent).toBe(`${line}${action}`);
});
