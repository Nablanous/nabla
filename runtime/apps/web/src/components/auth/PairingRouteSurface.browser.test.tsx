import "~/index.css";

import {
  ConnectionBlockedError,
  ConnectionTransientError,
} from "@nabla-engine/client-runtime/connection";
import { createMemoryHistory, RouterProvider } from "@tanstack/react-router";
import { describe, expect, it, vi } from "vite-plus/test";
import { userEvent } from "vite-plus/test/browser";

import { render, type Screen } from "../../../test/render";

const mocks = vi.hoisted(() => ({
  peekPairingTokenFromUrl: vi.fn<() => string | null>(() => null),
  stripPairingTokenFromUrl: vi.fn<() => void>(),
  resolveInitialServerAuthGateState: vi.fn(),
  submitServerAuthCredential: vi.fn<(credential: string) => Promise<void>>(),
  readHostedPairingRequest: vi.fn<
    () => { readonly host: string; readonly token: string; readonly label: string } | null
  >(() => null),
  connectPairingRun: vi.fn<() => Promise<unknown>>(),
}));

vi.mock("../../environments/primary", async () => {
  const actual = await vi.importActual<typeof import("../../environments/primary")>(
    "../../environments/primary",
  );
  return {
    ...actual,
    peekPairingTokenFromUrl: () => mocks.peekPairingTokenFromUrl(),
    stripPairingTokenFromUrl: () => mocks.stripPairingTokenFromUrl(),
    resolveInitialServerAuthGateState: () => mocks.resolveInitialServerAuthGateState(),
    submitServerAuthCredential: (credential: string) =>
      mocks.submitServerAuthCredential(credential),
  };
});

vi.mock("../../hostedPairing", async () => {
  const actual = await vi.importActual<typeof import("../../hostedPairing")>("../../hostedPairing");
  return {
    ...actual,
    readHostedPairingRequest: () => mocks.readHostedPairingRequest(),
  };
});

vi.mock("../../state/use-atom-command", () => ({
  useAtomCommand: () => () => mocks.connectPairingRun(),
}));

import {
  PAIRING_ERROR_MESSAGES,
  PrimaryEnvironmentPairingCredentialRejectedError,
  PrimaryEnvironmentRequestError,
} from "../../environments/primary";
import { getRouter } from "../../router";
import { HostedPairingRouteSurface, PairingRouteSurface } from "./PairingRouteSurface";

const LOOPBACK_AUTH = {
  policy: "loopback-browser",
  bootstrapMethods: ["one-time-token"],
  sessionMethods: ["browser-session-cookie"],
  sessionCookieName: "nabla_engine_session",
} as const;

function resetPairingMocks(): Disposable {
  vi.clearAllMocks();
  mocks.peekPairingTokenFromUrl.mockReturnValue(null);
  mocks.readHostedPairingRequest.mockReturnValue(null);
  return {
    [Symbol.dispose]() {
      vi.clearAllMocks();
      mocks.peekPairingTokenFromUrl.mockReturnValue(null);
      mocks.readHostedPairingRequest.mockReturnValue(null);
    },
  };
}

// Compares the whole screen, so a form, heading, help text or host address fails it too.
async function expectFailureScreen(
  screen: Screen,
  { line, rawMarker }: { readonly line: string; readonly rawMarker: string },
): Promise<void> {
  const mainScreen = `${line}Try againDetails`;
  const mainLine = screen.getByRole("alert");
  await expect.element(mainLine).toHaveTextContent(line);
  expect(screen.container.textContent).toBe(mainScreen);
  expect(screen.container.querySelector("input")).toBeNull();

  const detailsToggle = screen.getByRole("button", { name: "Details" });
  await userEvent.click(detailsToggle);
  const details = screen.getByTestId("pairing-error-details");
  await expect.element(details).toBeVisible();
  expect(details.element().textContent).toContain(rawMarker);
  expect(mainLine.element().textContent).toBe(line);

  await userEvent.click(detailsToggle);
  await expect.element(detailsToggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.container.textContent).toBe(mainScreen);
}

describe("PairingRouteSurface", () => {
  it("keeps an initial session check failure off the /pair route's main screen", async () => {
    using _mocks = resetPairingMocks();
    mocks.resolveInitialServerAuthGateState.mockRejectedValueOnce(
      new PrimaryEnvironmentRequestError({
        operation: "fetch-session-state",
        status: 500,
        cause: new Error("session service failed"),
      }),
    );
    const router = getRouter(createMemoryHistory({ initialEntries: ["/pair"] }));

    // The app's router owns the root error boundary for this test.
    await using screen = await render(<RouterProvider router={router} />, { router: false });

    await expectFailureScreen(screen, {
      line: "Couldn't pair with this environment.",
      rawMarker: "fetch-session-state (HTTP 500)",
    });
  });

  it.each([
    {
      label: "PrimaryEnvironmentRequestError (HTTP 500)",
      error: new PrimaryEnvironmentRequestError({
        operation: "exchange-bootstrap-credential",
        status: 500,
        cause: new Error("upstream rpc panic"),
      }),
      rawMarker: "exchange-bootstrap-credential",
    },
    {
      label: "raw exception message",
      error: new Error("RPC auth exchange failed: ECONNREFUSED 127.0.0.1:43773"),
      rawMarker: "ECONNREFUSED",
    },
    {
      label: "raw RPC/auth JSON error body",
      error: new Error('{"code":"auth_invalid","reason":"token_expired","traceId":"tr-ui-42"}'),
      rawMarker: "tr-ui-42",
    },
    {
      label: "stack-like error string",
      error:
        "Error: auth failed\n    at exchangeBootstrapCredential (auth.ts:224:11)\n    at submit (PairingRouteSurface.tsx:49:5)",
      rawMarker: "at exchangeBootstrapCredential",
    },
  ])(
    "replaces the form with one line for $label, and Try again brings the form back",
    async ({ error, rawMarker }) => {
      using _mocks = resetPairingMocks();
      mocks.submitServerAuthCredential.mockRejectedValueOnce(error);

      await using screen = await render(
        <PairingRouteSurface auth={LOOPBACK_AUTH} onAuthenticated={vi.fn()} />,
      );

      await userEvent.fill(screen.getByLabelText("Pairing token"), "test-pairing-code");
      await userEvent.click(screen.getByRole("button", { name: "Continue" }));

      await expectFailureScreen(screen, {
        line: "Couldn't pair with this environment.",
        rawMarker,
      });

      await userEvent.click(screen.getByRole("button", { name: "Try again" }));
      await expect.element(screen.getByLabelText("Pairing token")).toHaveValue("test-pairing-code");
    },
  );

  it("sanitizes raw initialErrorMessage strings and moves them into collapsed Details", async () => {
    using _mocks = resetPairingMocks();

    await using screen = await render(
      <PairingRouteSurface
        auth={LOOPBACK_AUTH}
        initialErrorMessage='{"code":"auth_invalid","message":"JWT verify failed\n    at verifyJwt (auth.ts:88:3)"}'
        onAuthenticated={vi.fn()}
      />,
    );

    await expectFailureScreen(screen, {
      line: "Couldn't pair with this environment.",
      rawMarker: "verifyJwt",
    });
  });

  it("shortens a known initialErrorMessage and hides initialErrorDetail until expanded", async () => {
    using _mocks = resetPairingMocks();

    await using screen = await render(
      <PairingRouteSurface
        auth={LOOPBACK_AUTH}
        initialErrorMessage={PAIRING_ERROR_MESSAGES.credentialForbidden}
        initialErrorDetail="Primary environment request failed during exchange-bootstrap-credential (HTTP 403)."
        onAuthenticated={vi.fn()}
      />,
    );

    await expectFailureScreen(screen, {
      line: "This pairing token isn't allowed here.",
      rawMarker: "exchange-bootstrap-credential (HTTP 403)",
    });
  });

  it("renders no Details toggle for a plain rejected pairing token", async () => {
    using _mocks = resetPairingMocks();
    mocks.submitServerAuthCredential.mockRejectedValueOnce(
      new PrimaryEnvironmentPairingCredentialRejectedError({ providedLength: 8, cause: null }),
    );

    await using screen = await render(
      <PairingRouteSurface auth={LOOPBACK_AUTH} onAuthenticated={vi.fn()} />,
    );

    await userEvent.fill(screen.getByLabelText("Pairing token"), "wrong-token");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));

    await expect.element(screen.getByRole("alert")).toBeVisible();
    expect(screen.container.textContent).toBe("Invalid pairing token.Try again");
  });
});

describe("HostedPairingRouteSurface", () => {
  it.each([
    {
      label: "ConnectionTransientError with raw endpoint and HTTP status",
      failure: new ConnectionTransientError({
        reason: "remote-unavailable",
        detail:
          "Remote environment endpoint http://127.0.0.1:56001/.well-known/nabla-engine/environment returned undeclared status 404.",
      }),
      line: "Couldn't reach this environment.",
      rawMarker: "returned undeclared status 404",
    },
    {
      label: "ConnectionBlockedError with raw auth error body",
      failure: new ConnectionBlockedError({
        reason: "authentication",
        detail: '{"code":"auth_invalid","reason":"expired","traceId":"tr-hosted-9"}',
      }),
      line: "This pairing link wasn't accepted.",
      rawMarker: "tr-hosted-9",
    },
    {
      label: "stack-like failure string",
      failure: new Error(
        "Handshake failed\n    at preparePairingRegistration (onboarding.ts:106:11)",
      ),
      line: "Couldn't pair with this environment.",
      rawMarker: "at preparePairingRegistration",
    },
  ])(
    "keeps $label and the host address off the main screen",
    async ({ failure, line, rawMarker }) => {
      using _mocks = resetPairingMocks();
      mocks.readHostedPairingRequest.mockReturnValue({
        host: "http://127.0.0.1:56001",
        token: "hosted-token-1",
        label: "Workstation",
      });
      let finishConnecting!: (result: unknown) => void;
      mocks.connectPairingRun.mockReturnValueOnce(
        new Promise((resolve) => {
          finishConnecting = resolve;
        }),
      );

      await using screen = await render(<HostedPairingRouteSurface />);

      await expect
        .element(screen.getByRole("heading", { name: "Pairing environment" }))
        .toBeVisible();
      expect(screen.container.textContent).not.toContain("127.0.0.1:56001");

      finishConnecting({
        _tag: "Failure",
        cause: { reasons: [{ _tag: "Fail", error: failure }] },
      });

      await expectFailureScreen(screen, { line, rawMarker });
      expect(screen.container.textContent).not.toContain("127.0.0.1:56001");
    },
  );

  it("offers to open the app when the pairing link can't be retried", async () => {
    using _mocks = resetPairingMocks();

    await using screen = await render(<HostedPairingRouteSurface />);

    await expect.element(screen.getByRole("alert")).toBeVisible();
    expect(screen.container.textContent).toBe("This pairing link is incomplete.Open app");
  });
});
