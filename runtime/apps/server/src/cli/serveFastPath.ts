// `serve` flags the fast path accepts. Anything else (help, version, log level, a positional
// directory, a repeated flag) goes through the full CLI so its parsing and errors stay its own.
const VALUE_FLAGS: ReadonlySet<string> = new Set(["--base-dir", "--host", "--dev-url"]);
const INTEGER_FLAGS: ReadonlySet<string> = new Set([
  "--port",
  "--bootstrap-fd",
  "--tailscale-serve-port",
]);
const BOOLEAN_FLAGS: ReadonlySet<string> = new Set([
  "--no-browser",
  "--lan",
  "--tailscale-serve",
  "--log-websocket-events",
  "--log-ws-events",
  "--exit-on-stdin-eof",
]);

/** Whether `serve <args>` can skip loading the full CLI: `args` follow `serve` on the command line. */
export function isServeFastPathArgs(args: ReadonlyArray<string>): boolean {
  const seen = new Set<string>();
  for (let index = 0; index < args.length; index++) {
    const arg = args[index]!;
    const equals = arg.indexOf("=");
    const name = equals === -1 ? arg : arg.slice(0, equals);
    if (seen.has(name)) return false;
    seen.add(name);
    if (BOOLEAN_FLAGS.has(name)) {
      if (equals !== -1) return false;
      continue;
    }
    const integer = INTEGER_FLAGS.has(name);
    if (!integer && !VALUE_FLAGS.has(name)) return false;
    const value = equals === -1 ? args[++index] : arg.slice(equals + 1);
    if (value === undefined || value.length === 0 || value.startsWith("-")) return false;
    if (integer && !/^\d+$/u.test(value)) return false;
  }
  return true;
}
