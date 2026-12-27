// @effect-diagnostics nodeBuiltinImport:off globalDate:off - Runs inside Vite's Node server, before any Effect runtime.
/**
 * Nabla: the dev web's half of remote browser access (interface 6b). Vite serves the web and HMR
 * with no auth, so it gives the server's refusals (a peer that is not loopback in either mode,
 * every proxied request while remote access is off) before its middleware, proxy and HMR socket,
 * and while on sends `frame-ancestors`.
 */
import * as NodeFS from "node:fs";
import type * as NodeHttp from "node:http";
import * as NodePath from "node:path";
import type * as NodeStream from "node:stream";

import {
  NABLA_FRAME_ANCESTORS_ENV,
  parseExactShellOrigins,
} from "@nabla-engine/shared/nablaIdentity";
import {
  NABLA_REMOTE_ACCESS_PROBLEM_MESSAGE,
  NABLA_REMOTE_LOGINS_ENV,
  NABLA_REMOTE_ORIGIN_ENV,
  type NablaRemoteAccess,
  type NablaRemoteRefusalReason,
  nablaRefusalBody,
  nablaRemoteRefusal,
  parseNablaRemoteAccess,
  readEnvironmentName,
} from "@nabla-engine/shared/nablaRemoteAccess";
import type { Connect, Plugin, ViteDevServer } from "vite-plus";

const REFUSAL_LOG_INTERVAL_MS = 60_000;
const REFUSED_UPGRADE = "HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n";

type Environment = Readonly<Record<string, string | undefined>>;

/**
 * Remote access as the server would read it from the same environment, or undefined while it is
 * off. Pass the environment Vite was launched with, never one with `.env` merged in. Throws the
 * server's own message when the server would refuse to start.
 */
export function readNablaRemoteDevAccess(environment: Environment): NablaRemoteAccess | undefined {
  const parsed = parseNablaRemoteAccess({
    origin: readEnvironmentName(environment, NABLA_REMOTE_ORIGIN_ENV),
    logins: readEnvironmentName(environment, NABLA_REMOTE_LOGINS_ENV),
    frameAncestors: readEnvironmentName(environment, NABLA_FRAME_ANCESTORS_ENV),
    embedSecretFile: readEnvironmentName(environment, "NABLA_EMBED_SECRET_FILE"),
  });
  if (parsed.problem !== undefined) {
    throw new Error(NABLA_REMOTE_ACCESS_PROBLEM_MESSAGE[parsed.problem]);
  }
  return parsed.access;
}

/**
 * Vite's `allowedHosts`: exactly the remote host while remote access is on, and nothing while it is
 * off, so Vite answers only the names it always allows (`localhost`, `*.localhost`, IP addresses).
 */
export function nablaDevAllowedHosts(access: NablaRemoteAccess | undefined): Array<string> {
  return access === undefined ? [] : [access.hostname];
}

/**
 * The dev web's log beside the server's own logs, when the dev runner names the home. The dev
 * runner starts `vp` in a console of its own that nobody sees, so Vite's console alone reaches no
 * one (as `dev-watch.log` says for the server's watcher).
 */
export function nablaDevWebLogPath(environment: Environment): string | undefined {
  const home = readEnvironmentName(environment, "NABLAENGINE_HOME")?.trim();
  return home === undefined || home === ""
    ? undefined
    : NodePath.join(home, "userdata", "logs", "dev-web.log");
}

/** Appends each line with its time; a line that cannot be written is dropped. */
const appendLogLine =
  (file: string) =>
  (line: string): void => {
    try {
      NodeFS.mkdirSync(NodePath.dirname(file), { recursive: true });
      NodeFS.appendFileSync(file, `${new Date().toISOString()} ${line}\n`);
    } catch {
      // The gate answers whether or not its log can be written.
    }
  };

const refusalOf = (
  request: NodeHttp.IncomingMessage,
  upgrade: boolean,
  access: NablaRemoteAccess | undefined,
): NablaRemoteRefusalReason | undefined =>
  nablaRemoteRefusal(
    {
      method: request.method ?? "GET",
      path: request.url ?? "",
      upgrade,
      peerAddress: request.socket.remoteAddress,
      headers: request.headers,
    },
    access,
  );

/**
 * The gate as Vite installs it, with `access` undefined while remote access is off; `log` hears
 * each refusal reason at most once a minute, and never anything from the request.
 */
export function makeNablaRemoteGate(
  access: NablaRemoteAccess | undefined,
  log: (line: string) => void,
  now: () => number = Date.now,
) {
  const lastLogged = new Map<NablaRemoteRefusalReason, number>();
  const report = (reason: NablaRemoteRefusalReason) => {
    const at = now();
    const last = lastLogged.get(reason);
    if (last !== undefined && at - last < REFUSAL_LOG_INTERVAL_MS) return;
    lastLogged.set(reason, at);
    log(`[nabla] refused a remote request (${reason})`);
  };
  // Remote access is on only with a shell origin listed, so the list is never empty. While it is
  // off the dev web sends no `frame-ancestors`, as before (interface 6, Framing window).
  const frameAncestors =
    access === undefined ? undefined : `frame-ancestors ${access.shellOrigins.join(" ")}`;

  const middleware: Connect.NextHandleFunction = (request, response, next) => {
    const reason = refusalOf(request, false, access);
    if (reason !== undefined) {
      report(reason);
      response.statusCode = 403;
      response.setHeader("content-type", "application/json");
      response.setHeader("cache-control", "no-store");
      response.end(JSON.stringify(nablaRefusalBody(access)));
      return;
    }
    if (frameAncestors !== undefined) {
      response.setHeader("content-security-policy", frameAncestors);
    }
    next();
  };

  /** True when the upgrade was refused: the socket got the 403 and is closed. */
  const refuseUpgrade = (request: NodeHttp.IncomingMessage, socket: NodeStream.Duplex) => {
    const reason = refusalOf(request, true, access);
    if (reason === undefined) return false;
    report(reason);
    socket.end(REFUSED_UPGRADE);
    socket.destroy();
    return true;
  };

  return { middleware, refuseUpgrade };
}

/**
 * Puts the gate in front of the dev server, on or off: first in the connect stack, and before any
 * `upgrade` listener (HMR, the `/ws` and `/api` proxy) whenever it was added. A refusal is a warning
 * on Vite's console and a line in `logFile`, when one is named.
 */
export function nablaRemoteGatePlugin(
  access: NablaRemoteAccess | undefined,
  logFile?: string,
): Plugin {
  return {
    name: "nabla:remote-gate",
    apply: "serve",
    enforce: "pre",
    configureServer(server: ViteDevServer) {
      const record = logFile === undefined ? undefined : appendLogLine(logFile);
      const gate = makeNablaRemoteGate(access, (line) => {
        server.config.logger.warn(line);
        record?.(line);
      });
      // Vite installs its CORS middleware (which answers every preflight itself), its host check and
      // its invalid-request check before any `configureServer` hook runs, so `use` would put the gate
      // after them and a proxied OPTIONS would get Vite's 204. Hence the front of the stack.
      server.middlewares.stack.unshift({ route: "", handle: gate.middleware });
      const httpServer = server.httpServer;
      if (httpServer === null) return;
      const emit = httpServer.emit.bind(httpServer) as (
        event: string | symbol,
        ...args: Array<unknown>
      ) => boolean;
      httpServer.emit = ((event: string | symbol, ...args: Array<unknown>) => {
        if (
          event === "upgrade" &&
          gate.refuseUpgrade(args[0] as NodeHttp.IncomingMessage, args[1] as NodeStream.Duplex)
        ) {
          return true;
        }
        return emit(event, ...args);
      }) as typeof httpServer.emit;
    },
  };
}

/**
 * The dev-only define the embed bridge reads: exact shell origins, space separated. Remote access
 * on: its shell origins; else the launch environment's `NABLA_FRAME_ANCESTORS`, the list the built
 * server sends as `frame-ancestors`. A build gets none, so it never widens what a built web trusts.
 */
export function nablaDevShellOriginsDefine(
  command: "serve" | "build",
  access: NablaRemoteAccess | undefined,
  environment: Environment,
): string {
  if (command !== "serve") return "";
  const configured =
    access !== undefined
      ? access.shellOrigins.join(" ")
      : (readEnvironmentName(environment, NABLA_FRAME_ANCESTORS_ENV) ?? "");
  return parseExactShellOrigins(configured).join(" ");
}
