/**
 * Loads every native module of a baked engine layer and prints their names as JSON. The bake runs
 * it on the machine it bakes for, and Nabla's Mac smoke runs it on a Mac, in the layer's server
 * folder: `node --input-type=module --eval "<this file>" <server folder> <empty folder>`. Bare
 * imports of an `--eval` module resolve from there and nowhere else.
 */
const { createRequire } = await import("node:module");
const { join } = await import("node:path");
const [serverDir, probeRoot] = process.argv.slice(1);
const require = createRequire(join(serverDir, "package.json"));
const loaded = [];
// node-pty loads its addons when a terminal starts; load them the way it does.
const { loadNativeModule } = require("node-pty/lib/utils.js");
// oxlint-disable-next-line engine/no-global-process-runtime -- Runs with --eval, without an Effect runtime.
const addons = process.platform === "win32" ? ["conpty", "conpty_console_list"] : ["pty"];
for (const name of addons) {
  const { module } = loadNativeModule(name);
  if (module === null || typeof module !== "object") {
    throw new Error(`node-pty ${name} is not an addon`);
  }
}
loaded.push("node-pty");
if (typeof require("@napi-rs/keyring").Entry !== "function") {
  throw new Error("@napi-rs/keyring has no Entry");
}
loaded.push("@napi-rs/keyring");
if (typeof require("ffi-rs").load !== "function") throw new Error("ffi-rs has no load");
loaded.push("ffi-rs");
if (typeof require("koffi").load !== "function") throw new Error("koffi has no load");
loaded.push("koffi");
const { FileFinder } = await import("@ff-labs/fff-node");
const finder = FileFinder.create({
  basePath: probeRoot,
  frecencyDbPath: join(probeRoot, "frecency.mdb"),
  historyDbPath: join(probeRoot, "history.mdb"),
  disableWatch: true,
  disableMmapCache: true,
  disableContentIndexing: true,
});
if (!finder.ok) throw new Error(finder.error);
finder.value.destroy();
loaded.push("@ff-labs/fff-node");
// version() loads the library and its ggml siblings without starting a backend.
const transcribe = await import("transcribe-cpp");
if (typeof transcribe.version().version !== "string") {
  throw new Error("transcribe-cpp reported no version");
}
loaded.push("transcribe-cpp");
console.log(JSON.stringify(loaded));
