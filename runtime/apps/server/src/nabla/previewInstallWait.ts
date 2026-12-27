import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";

import * as PreviewBrowser from "../preview/PreviewBrowser.ts";
import type * as ServerBrowser from "../preview/ServerBrowser.ts";

const REPORT_INTERVAL = "500 millis";
const isInstalling = Schema.is(PreviewBrowser.PreviewBrowserInstallingError);

/**
 * Attaches a viewer whose first tab may have to download the headless browser, and
 * reports how far the download is. The installer turns a caller away after 45
 * seconds; a viewer has nothing to retry by hand, so it goes on waiting here.
 */
export const attachReportingInstall = <A, R, E1, R1, E2, R2>(input: {
  readonly attach: Effect.Effect<
    A,
    ServerBrowser.ServerBrowserTabNotFoundError | ServerBrowser.ServerBrowserLaunchError,
    R
  >;
  readonly installing: PreviewBrowser.PreviewBrowser["Service"]["installing"];
  readonly report: (
    progress: PreviewBrowser.PreviewBrowserInstallProgress,
  ) => Effect.Effect<void, E1, R1>;
  /** Fails once the viewer is gone, so an abandoned wait does not outlive it. */
  readonly viewerLeft: Effect.Effect<never, E2, R2>;
}) => {
  const reportInstall = input.installing.pipe(
    Effect.flatMap(
      Option.match({ onNone: () => Effect.void, onSome: (progress) => input.report(progress) }),
    ),
    Effect.andThen(Effect.sleep(REPORT_INTERVAL)),
    Effect.forever,
  );
  return input.attach.pipe(
    Effect.retry({
      while: (error) => error._tag === "ServerBrowserLaunchError" && isInstalling(error.cause),
    }),
    Effect.raceFirst(reportInstall),
    Effect.raceFirst(input.viewerLeft),
  );
};
