import type { AuthSessionState } from "@nabla-engine/contracts";
import * as Cause from "effect/Cause";
import { ChevronDownIcon, ChevronRightIcon } from "lucide-react";
import React, { startTransition, useEffect, useEffectEvent, useId, useRef, useState } from "react";

import { connectPairing } from "../../connection/onboarding";
import {
  describePrimaryAuthError,
  extractRawErrorDetail,
  isKnownPairingErrorMessage,
  PAIRING_ERROR_MESSAGES,
  type PairingFailurePresentation,
  peekPairingTokenFromUrl,
  stripPairingTokenFromUrl,
  submitServerAuthCredential,
} from "../../environments/primary";
import { readHostedPairingRequest } from "../../hostedPairing";
import { joinRuntimePath } from "../../lib/basePath";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { StandalonePage, StandalonePageHeader } from "../ui/standalone-page";
import { useAtomCommand } from "../../state/use-atom-command";

const PAIRING_FAILURE_LINES: Record<PairingFailurePresentation["message"], string> = {
  [PAIRING_ERROR_MESSAGES.credentialRequired]: "Enter a pairing token to continue.",
  [PAIRING_ERROR_MESSAGES.credentialRejected]: "Invalid pairing token.",
  [PAIRING_ERROR_MESSAGES.credentialForbidden]: "This pairing token isn't allowed here.",
  [PAIRING_ERROR_MESSAGES.unreachable]: "Couldn't reach this environment.",
  [PAIRING_ERROR_MESSAGES.timeout]: "Pairing timed out.",
  [PAIRING_ERROR_MESSAGES.requestFailed]: "Couldn't pair with this environment.",
  [PAIRING_ERROR_MESSAGES.generic]: "Couldn't pair with this environment.",
};

const HOSTED_PAIRING_ERROR_MESSAGES = {
  incompleteLink: "This pairing link is incomplete.",
  alreadyUsed: "This pairing link was already used.",
  rejected: "This pairing link wasn't accepted.",
  forbidden: "This pairing link isn't allowed here.",
  invalidLink: "This pairing link couldn't be used.",
  unsupported: "This environment isn't compatible with this app.",
  unreachable: "Couldn't reach this environment.",
  timeout: "Pairing timed out.",
  approvalPending: "Waiting for approval on the host.",
  generic: "Couldn't pair with this environment.",
} as const;

type HostedPairingErrorMessage =
  (typeof HOSTED_PAIRING_ERROR_MESSAGES)[keyof typeof HOSTED_PAIRING_ERROR_MESSAGES];

export function PairingPendingSurface() {
  return (
    <StandalonePage>
      <StandalonePageHeader
        title="Pairing with this environment"
        description="Validating the pairing link and preparing your session."
      />
    </StandalonePage>
  );
}

export function PairingLoadFailureSurface({
  error,
  onRetry,
}: {
  readonly error: unknown;
  readonly onRetry: () => void;
}) {
  return (
    <PairingFailure
      line={PAIRING_FAILURE_LINES[PAIRING_ERROR_MESSAGES.requestFailed]}
      detail={extractRawErrorDetail(error)}
      action="Try again"
      onAction={onRetry}
    />
  );
}

export function PairingRouteSurface({
  auth,
  initialErrorMessage,
  initialErrorDetail,
  onAuthenticated,
}: {
  auth: AuthSessionState["auth"];
  initialErrorMessage?: string;
  initialErrorDetail?: string;
  onAuthenticated: () => void;
}) {
  const [autoPairToken] = useState(peekPairingTokenFromUrl);
  const [credential, setCredential] = useState(autoPairToken ?? "");
  const [errorState, setErrorState] = useState<PairingFailurePresentation | null>(() =>
    normalizeInitialPairingFailure(initialErrorMessage, initialErrorDetail),
  );
  const [isSubmitting, setIsSubmitting] = useState(false);
  const autoSubmitAttemptedRef = useRef(false);

  const submitCredential = async (nextCredential: string) => {
    setIsSubmitting(true);
    setErrorState(null);

    const submitFailure = await submitServerAuthCredential(nextCredential).then(
      () => null,
      (error) => describePrimaryAuthError(error),
    );

    setIsSubmitting(false);

    if (submitFailure) {
      setErrorState(submitFailure);
      return;
    }

    startTransition(() => {
      onAuthenticated();
    });
  };

  const handleSubmit = async (event?: React.SubmitEvent<HTMLFormElement>) => {
    event?.preventDefault();
    await submitCredential(credential);
  };

  const autoSubmit = useEffectEvent((token: string) => {
    void submitCredential(token);
  });

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- strips the pairing token from the URL and submits it once when the route carries one
  useEffect(() => {
    if (!autoPairToken || autoSubmitAttemptedRef.current) {
      return;
    }

    autoSubmitAttemptedRef.current = true;
    stripPairingTokenFromUrl();
    autoSubmit(autoPairToken);
  }, [autoPairToken]);

  if (errorState) {
    return (
      <PairingFailure
        line={PAIRING_FAILURE_LINES[errorState.message]}
        detail={errorState.detail}
        action="Try again"
        onAction={() => setErrorState(null)}
      />
    );
  }

  return (
    <StandalonePage>
      <StandalonePageHeader
        title="Pair with this environment"
        description={describeAuthGate(auth.bootstrapMethods)}
      />

      <form className="mt-6 space-y-4" onSubmit={(event) => void handleSubmit(event)}>
        <div className="space-y-2">
          <label className="text-sm font-medium" htmlFor="pairing-token">
            Pairing token
          </label>
          <Input
            id="pairing-token"
            autoCapitalize="none"
            autoComplete="off"
            autoCorrect="off"
            disabled={isSubmitting}
            nativeInput
            onChange={(event) => setCredential(event.currentTarget.value)}
            placeholder="Paste a one-time token or pairing secret"
            spellCheck={false}
            value={credential}
          />
        </div>

        <div className="flex flex-wrap gap-2">
          <Button disabled={isSubmitting} size="sm" type="submit">
            {isSubmitting ? "Pairing..." : "Continue"}
          </Button>
          <Button
            disabled={isSubmitting}
            onClick={() => window.location.reload()}
            size="sm"
            variant="outline"
          >
            Reload app
          </Button>
        </div>
      </form>

      <div className="mt-6 rounded-lg border border-border/70 bg-background/55 px-3 py-3 text-xs leading-relaxed text-muted-foreground">
        {describeSupportedMethods(auth.bootstrapMethods)}
      </div>
    </StandalonePage>
  );
}

export function HostedPairingRouteSurface() {
  const connectPairingEnvironment = useAtomCommand(connectPairing, {
    reportFailure: false,
  });
  const [request] = useState(readHostedPairingRequest);
  const [status, setStatus] = useState<"pairing" | "paired" | "error">(
    request ? "pairing" : "error",
  );
  const [message, setMessage] = useState<string>(
    request ? "Connecting to this environment." : HOSTED_PAIRING_ERROR_MESSAGES.incompleteLink,
  );
  const [errorDetail, setErrorDetail] = useState<string | undefined>(undefined);
  const [canRetry, setCanRetry] = useState(false);
  const submitAttemptedRef = useRef(false);
  const tokenSubmittedRef = useRef(false);

  const submitHostedPairingRequest = async () => {
    if (!request) {
      setStatus("error");
      setMessage(HOSTED_PAIRING_ERROR_MESSAGES.incompleteLink);
      setErrorDetail(undefined);
      setCanRetry(false);
      return;
    }

    if (tokenSubmittedRef.current) {
      setStatus("error");
      setMessage(HOSTED_PAIRING_ERROR_MESSAGES.alreadyUsed);
      setErrorDetail(undefined);
      setCanRetry(false);
      return;
    }

    setStatus("pairing");
    setMessage("Connecting to this environment.");
    setErrorDetail(undefined);
    setCanRetry(false);
    tokenSubmittedRef.current = true;

    const result = await connectPairingEnvironment({
      host: request.host,
      pairingCode: request.token,
    });
    if (result._tag === "Success") {
      setStatus("paired");
      setMessage(`${request.label || "The environment"} is saved in this browser.`);
      setErrorDetail(undefined);
      return;
    }

    tokenSubmittedRef.current = false;
    setStatus("error");
    setCanRetry(true);
    const failure = describeHostedPairingError(Cause.squash(result.cause));
    setMessage(failure.message);
    setErrorDetail(failure.detail);
  };

  const submitOnMount = useEffectEvent(() => {
    void submitHostedPairingRequest();
  });

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- strips the pairing token from the URL and submits the hosted pairing request once on mount
  useEffect(() => {
    if (submitAttemptedRef.current) {
      return;
    }
    submitAttemptedRef.current = true;

    stripPairingTokenFromUrl();
    submitOnMount();
  }, []);

  const openApp = () => {
    window.location.href = joinRuntimePath("/");
  };

  if (status === "error") {
    return (
      <PairingFailure
        line={message}
        detail={errorDetail}
        action={canRetry ? "Try again" : "Open app"}
        onAction={canRetry ? () => void submitHostedPairingRequest() : openApp}
      />
    );
  }

  return (
    <StandalonePage>
      <StandalonePageHeader
        title={status === "paired" ? "Environment paired" : "Pairing environment"}
        description={message}
      />

      <div className="mt-6 flex flex-wrap gap-2">
        {status === "paired" ? (
          <Button size="sm" variant="outline" onClick={openApp}>
            Open app
          </Button>
        ) : (
          <Button disabled size="sm">
            Pairing...
          </Button>
        )}
      </div>
    </StandalonePage>
  );
}

function PairingFailure({
  line,
  detail,
  action,
  onAction,
}: {
  readonly line: string;
  readonly detail: string | undefined;
  readonly action: string;
  readonly onAction: () => void;
}) {
  return (
    <StandalonePage>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p role="alert" className="text-sm font-medium">
          {line}
        </p>
        <Button size="sm" variant="outline" onClick={onAction}>
          {action}
        </Button>
      </div>
      {detail ? <CollapsedErrorDetails key={detail} detail={detail} /> : null}
    </StandalonePage>
  );
}

function CollapsedErrorDetails({ detail }: { readonly detail: string }) {
  const [open, setOpen] = useState(false);
  const detailsId = useId();

  return (
    <div className="mt-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={detailsId}
        className="inline-flex cursor-pointer items-center gap-1 rounded-sm text-xs text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
        onClick={() => setOpen((current) => !current)}
      >
        {open ? (
          <ChevronDownIcon aria-hidden className="size-3.5 shrink-0 text-current!" />
        ) : (
          <ChevronRightIcon aria-hidden className="size-3.5 shrink-0 text-current!" />
        )}
        <span>Details</span>
      </button>
      {open ? (
        <pre
          id={detailsId}
          data-testid="pairing-error-details"
          className="mt-2 max-h-48 overflow-auto rounded-lg border border-border bg-background/80 px-3 py-2 font-mono text-xs whitespace-pre-wrap break-words text-foreground/85"
        >
          {detail}
        </pre>
      ) : null}
    </div>
  );
}

function normalizeInitialPairingFailure(
  initialErrorMessage?: string,
  initialErrorDetail?: string,
): PairingFailurePresentation | null {
  const trimmedMessage = initialErrorMessage?.trim() ?? "";
  const trimmedDetail = initialErrorDetail?.trim() ?? "";
  if (!trimmedMessage && !trimmedDetail) {
    return null;
  }
  if (trimmedMessage && isKnownPairingErrorMessage(trimmedMessage)) {
    const safeDetail =
      trimmedDetail && trimmedDetail !== trimmedMessage
        ? extractRawErrorDetail(trimmedDetail)
        : undefined;
    return {
      message: trimmedMessage,
      ...(safeDetail ? { detail: safeDetail } : {}),
    };
  }
  const rawDetail = extractRawErrorDetail(trimmedDetail || trimmedMessage);
  return {
    message: PAIRING_ERROR_MESSAGES.generic,
    ...(rawDetail ? { detail: rawDetail } : {}),
  };
}

function describeHostedPairingError(error: unknown): {
  readonly message: HostedPairingErrorMessage;
  readonly detail?: string;
} {
  const detail = extractRawErrorDetail(error);
  let message: HostedPairingErrorMessage = HOSTED_PAIRING_ERROR_MESSAGES.generic;

  if (typeof error === "object" && error !== null && "_tag" in error && "reason" in error) {
    const tag = (error as { readonly _tag?: unknown })._tag;
    const reason = (error as { readonly reason?: unknown }).reason;
    if (tag === "ConnectionBlockedError") {
      switch (reason) {
        case "authentication":
          message = HOSTED_PAIRING_ERROR_MESSAGES.rejected;
          break;
        case "permission":
          message = HOSTED_PAIRING_ERROR_MESSAGES.forbidden;
          break;
        case "configuration":
          message = HOSTED_PAIRING_ERROR_MESSAGES.invalidLink;
          break;
        case "unsupported":
          message = HOSTED_PAIRING_ERROR_MESSAGES.unsupported;
          break;
      }
    } else if (tag === "ConnectionTransientError") {
      switch (reason) {
        case "network":
        case "transport":
        case "endpoint-unavailable":
        case "relay-unavailable":
        case "remote-unavailable":
          message = HOSTED_PAIRING_ERROR_MESSAGES.unreachable;
          break;
        case "timeout":
          message = HOSTED_PAIRING_ERROR_MESSAGES.timeout;
          break;
        case "approval-pending":
          message = HOSTED_PAIRING_ERROR_MESSAGES.approvalPending;
          break;
      }
    }
  } else if (
    error instanceof TypeError ||
    (error instanceof DOMException && error.name === "AbortError")
  ) {
    message = HOSTED_PAIRING_ERROR_MESSAGES.unreachable;
  }

  return {
    message,
    ...(detail && detail !== message ? { detail } : {}),
  };
}

function describeAuthGate(bootstrapMethods: ReadonlyArray<string>): string {
  if (bootstrapMethods.includes("desktop-bootstrap")) {
    return "This environment expects a trusted pairing credential before the app can connect.";
  }

  return "Enter a pairing token to start a session with this environment.";
}

function describeSupportedMethods(bootstrapMethods: ReadonlyArray<string>): string {
  if (
    bootstrapMethods.includes("desktop-bootstrap") &&
    bootstrapMethods.includes("one-time-token")
  ) {
    return "Desktop-managed pairing and one-time pairing tokens are both accepted for this environment.";
  }

  if (bootstrapMethods.includes("desktop-bootstrap")) {
    return "This environment is desktop-managed. Open it from the desktop app or paste a bootstrap credential if one was issued explicitly.";
  }

  return "This environment accepts one-time pairing tokens. Pairing links can open this page directly, or you can paste the token here.";
}
