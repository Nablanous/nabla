import { NABLA_FRAME_ANCESTORS_ENV, parseFrameAncestors } from "@nabla-engine/shared/nablaIdentity";
import * as Config from "effect/Config";
import * as Option from "effect/Option";

import { nablaEngineVariable } from "./NablaConfig.ts";

/**
 * The app can approve agents and start threads in one click, so only Nabla's own frontend may
 * frame it. X-Frame-Options cannot name origins, and browsers ignore it once CSP does.
 */
function spaFrameHeaders(origins: ReadonlyArray<string>): Readonly<Record<string, string>> {
  return origins.length === 0
    ? { "Content-Security-Policy": "frame-ancestors 'none'", "X-Frame-Options": "DENY" }
    : { "Content-Security-Policy": `frame-ancestors ${origins.join(" ")}` };
}

export const spaFrameHeadersConfig = nablaEngineVariable(NABLA_FRAME_ANCESTORS_ENV).pipe(
  Config.map((raw) => spaFrameHeaders(parseFrameAncestors(Option.getOrUndefined(raw)))),
);
