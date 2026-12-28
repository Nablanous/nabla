import { parseExactShellOrigins, parseFrameAncestors } from "@nabla-engine/shared/nablaIdentity";
import {
  NABLA_APP_ORIGINS_ENV,
  type NablaEngineEnvName,
  nablaEngineEnvironment,
} from "@nabla-engine/shared/nablaProviderEnvironment";

/**
 * The addresses of the Nabla app, which the engine's own browser never opens (Nabla D822). Nabla
 * signs in any browser of this machine that opens it, so an agent's tab there would hold the
 * owner's session: terminals, approvals and settings, past every permission of its thread.
 */
export interface AppAddresses {
  /** Chrome switches that stop every request to the app: pages, frames, popups, redirects, scripts. */
  readonly browserArgs: ReadonlyArray<string>;
  readonly includes: (url: string) => boolean;
}

/** What a page load of the app reports; the switches alone would call it a name that does not exist. */
export const APP_ADDRESS_FAILURE = { code: -20, description: "ERR_BLOCKED_BY_CLIENT" } as const;

/** Every way to write this machine, in the form Chrome compares with a request's host. */
const LOOPBACK_HOSTS = [
  "localhost",
  "localhost.",
  "*.localhost",
  "*.localhost.",
  "127.*",
  "0.0.0.0",
  "[::1]",
  "[::]",
  "[::ffff:*]",
];
/** Any other character, such as a comma, could end the rule an origin becomes. */
const PLAIN_HOST = /^(?:[a-z\d.-]+|\[[a-f\d:]+\])$/;
const DEFAULT_PORTS: Readonly<Record<string, string>> = {
  "http:": "80",
  "https:": "443",
  "ws:": "80",
  "wss:": "443",
};

// Only the fixed loopback rules have a wildcard, at most one per rule.
const matches = (pattern: string, value: string) => {
  const wildcard = pattern.indexOf("*");
  if (wildcard === -1) return value === pattern;
  return (
    value.length >= pattern.length - 1 &&
    value.startsWith(pattern.slice(0, wildcard)) &&
    value.endsWith(pattern.slice(wildcard + 1))
  );
};

const hostAndPort = (raw: string) => {
  const url = URL.parse(raw);
  const port = url?.port || DEFAULT_PORTS[url?.protocol ?? ""];
  return url && port ? { host: url.hostname, port } : undefined;
};

const appAddresses = (origins: ReadonlyArray<string>): AppAddresses => {
  const patterns = new Set<string>();
  for (const origin of origins) {
    const at = hostAndPort(origin);
    if (!at || !PLAIN_HOST.test(at.host)) continue;
    const hosts = LOOPBACK_HOSTS.some((host) => matches(host, at.host))
      ? LOOPBACK_HOSTS
      : [at.host, `${at.host}.`];
    for (const host of hosts) patterns.add(`${host}:${at.port}`);
  }
  const rules = [...patterns].map((pattern) => `MAP ${pattern} ^NOTFOUND`);
  return {
    browserArgs: rules.length === 0 ? [] : [`--host-resolver-rules=${rules.join(",")}`],
    includes: (url) => {
      const at = hostAndPort(url);
      if (!at) return false;
      return [...patterns].some((pattern) => matches(pattern, `${at.host}:${at.port}`));
    },
  };
};

/** The Nabla that started this engine; an engine on its own has none, so nothing is kept out. */
export const nablaAppAddresses = (
  environment: Readonly<Partial<Record<NablaEngineEnvName, string>>> = nablaEngineEnvironment(),
): AppAddresses => {
  const controlPlane = environment.NABLA_CONTROL_PLANE_URL?.trim();
  if (!controlPlane) return appAddresses([]);
  return appAddresses([
    controlPlane,
    ...parseFrameAncestors(environment.NABLA_FRAME_ANCESTORS),
    ...parseExactShellOrigins(environment[NABLA_APP_ORIGINS_ENV] ?? ""),
  ]);
};
