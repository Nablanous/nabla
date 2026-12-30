// Nabla: keeps a project's own settings from starting programs in OpenCode 2 (interface 4.15). A
// server reads the settings of every folder it is asked about. So a second one, started without any
// project's settings on the same data, is asked about the folders whose settings stay out.
import { TextGenerationError } from "@nabla-engine/contracts";
import { NablaHarnessStartError } from "@nabla-engine/provider-core/server/failure";
import {
  folderNotTrusted,
  folderStart,
  folderStartKey,
} from "@nabla-engine/provider-core/server/ProviderAdapter";
import type * as ProviderHost from "@nabla-engine/provider-core/server/ProviderHost";
import {
  linksStayHere,
  readProjectDocs,
} from "@nabla-engine/provider-core/server/runtimeInstructions";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import { fromLenientJson } from "@nabla-engine/shared/schemaJson";
import { fromYaml } from "@nabla-engine/shared/schemaYaml";
import { Session, type Permission } from "@opencode/client/effect";
import * as Cache from "effect/Cache";
import type * as Cause from "effect/Cause";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as FileSystem from "effect/FileSystem";
import * as Hash from "effect/Hash";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import type * as PlatformError from "effect/PlatformError";
import * as Queue from "effect/Queue";
import * as Schema from "effect/Schema";
import * as Scope from "effect/Scope";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";
import * as SubscriptionRef from "effect/SubscriptionRef";
import * as HttpClient from "effect/http/HttpClient";
import * as HttpClientError from "effect/http/HttpClientError";
import * as HttpClientRequest from "effect/http/HttpClientRequest";
import * as HttpClientResponse from "effect/http/HttpClientResponse";

import type * as OpenCodeRuntime from "./OpenCodeRuntime.ts";
import type * as OpenCode2Client from "./v2/OpenCode2Client.ts";

/** The usual server, or the one that leaves every project's settings out. */
export type Side = "usual" | "without";

type Trust = Pick<ProviderHost.NablaFolderTrustShape, "answerFor">;

/** Why OpenCode does not start in a folder whose settings it cannot leave out. */
export const notTrusted = (answer: Effect.Success<ReturnType<Trust["answerFor"]>>) =>
  new NablaHarnessStartError({ reason: folderNotTrusted(answer, "opencode"), retryable: false });

/**
 * The folder in which OpenCode reads a list or writes a short text: `cwd`, or `nobodys` where the
 * project's settings stay out.
 */
export const folderToRead = <Nobodys extends string | undefined>(
  trust: Trust,
  cwd: string,
  nobodys: Nobodys,
) =>
  trust
    .answerFor(cwd)
    .pipe(
      Effect.map((answer): string | Nobodys =>
        folderStart(answer, "opencode") === "without" ? nobodys : cwd,
      ),
    );

/**
 * OpenCode's own tools that take a chat to another folder, start one there or wake one there. Most
 * ask nobody, and that folder's programs would start before anyone answered for them. A job does
 * so too: OpenCode loads its folder again about every 30 seconds, with what has changed there.
 */
export const OTHER_FOLDER_TOOLS = [
  "automation_create",
  "automation_resume",
  "automation_update",
  "opencode_session_create",
  "opencode_session_move",
  "opencode_session_prompt",
  "opencode_api",
] as const;

/** OpenCode's own prompt advises the model to move its chat to a worktree. */
export const STAYS_IN_FOLDER =
  "This chat stays in its folder: OpenCode's tools `opencode.session.move`, " +
  "`opencode.session.create` and `opencode.session.prompt` are off here. Work in another folder, " +
  "such as a worktree, by its full path. `automation.create`, `automation.update` and " +
  "`automation.resume` and access to the OpenCode API are off too. " +
  "Plan later and repeated work with Nabla's own tools.";

const PROJECT_DOC_NOTE =
  "Nabla passes on this project's instruction files below, because OpenCode does not read this " +
  "project's settings here. Follow them as you follow any project's AGENTS.md: below what the " +
  "system and the user say. An agent you start here does not see them, so tell it what it needs.";

/** The project's instruction files, for a chat on the server that does not read them itself. */
export const projectInstructions = (cwd: string) =>
  readProjectDocs({ cwd, names: ["AGENTS.md", "CLAUDE.md"] }).pipe(
    Effect.map((docs) =>
      docs.length === 0
        ? undefined
        : [
            "<project_instructions>",
            PROJECT_DOC_NOTE,
            ...docs.map(({ file, text }) => `Instructions from: ${file}\n${text.trim()}`),
            "</project_instructions>",
          ].join("\n\n"),
    ),
  );

/**
 * A server that watches its folders takes changed settings over at once, before anyone could be
 * asked about them. Without the watcher `enter` has them read again.
 */
export const usualEnvironment = (environment: NodeJS.ProcessEnv): NodeJS.ProcessEnv => ({
  ...environment,
  OPENCODE_FILEWATCHER_DISABLE: "1",
  OPENCODE_DISABLE_FILEWATCHER: "1",
});

// As OpenCode reads its settings: comments and a last comma are fine.
const decodeSettings = Schema.decodeUnknownOption(
  fromLenientJson(Schema.Record(Schema.String, Schema.Unknown)),
);
const encodeSettings = Schema.encodeSync(
  Schema.fromJsonString(Schema.Record(Schema.String, Schema.Unknown)),
);

/**
 * The jobs a person scheduled in OpenCode stay with the usual server. A project may forbid sharing
 * its chats, which this one server cannot hear for each, so none of them is shared by itself.
 */
const withoutJobs = (content: string | undefined) => {
  const settings = content?.trim() ? decodeSettings(content) : Option.some({});
  // Settings that cannot be read stay as they are; such a job then runs here, without the project's.
  return Option.match(settings, {
    onNone: () => content,
    onSome: (kept) => encodeSettings({ ...kept, automations: false, share: "disabled" }),
  });
};

/** OpenCode 2.0 and later know one or the other of each pair of names. */
export const withoutProjectEnvironment = (environment: NodeJS.ProcessEnv): NodeJS.ProcessEnv => ({
  ...usualEnvironment(environment),
  OPENCODE_CONFIG_PROJECT_DISABLE: "1",
  OPENCODE_DISABLE_PROJECT_CONFIG: "1",
  OPENCODE_CONFIG_CONTENT: withoutJobs(environment.OPENCODE_CONFIG_CONTENT),
});

/** A rule of the project's own settings that refuses something, or has OpenCode ask first. */
export interface ProjectRule {
  /** Missing: for every agent. */
  readonly agent: string | undefined;
  readonly action: string;
  readonly resource: string;
  readonly effect: "ask" | "deny";
}

/**
 * A provider (`*`: every one) that a project rules out, or lets in again: by its name, or by the
 * account that stands behind it (`integration.use`, `<name>#<account>`). The last of each counts.
 */
export interface ProviderRule {
  readonly action: string;
  readonly resource: string;
  readonly effect: unknown;
}

/** What a project's own settings refuse, for a chat on the server that does not read them. */
export interface ProjectLimits {
  /** In OpenCode the rules of a chat come after these. */
  readonly rules: ReadonlyArray<ProjectRule>;
  /** What no rule of a chat lifts: policies, questions first, and servers that are switched off. */
  readonly held: ReadonlyArray<Omit<ProjectRule, "agent">>;
  readonly providers: ReadonlyArray<ProviderRule>;
}

const decodeProjectSettings = Schema.decodeUnknownOption(fromLenientJson(Schema.Unknown));
const recordOf = (value: unknown): Readonly<Record<string, unknown>> =>
  typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
const listOf = (value: unknown): ReadonlyArray<unknown> => (Array.isArray(value) ? value : []);
const textsOf = (value: unknown) => listOf(value).filter((entry) => typeof entry === "string");

// OpenCode 1's names of what OpenCode 2 calls otherwise.
const ACTION_NAMES = new Map([
  ["apply_patch", "edit"],
  ["bash", "shell"],
  ["patch", "edit"],
  ["task", "subagent"],
  ["write", "edit"],
]);

// Every tool of OpenCode's own; the last one stands for connected tools and other folders.
const READING_TOOLS = ["glob", "grep", "read"];
const EVERY_TOOL = [
  ...READING_TOOLS,
  "browser",
  "edit",
  "question",
  "shell",
  "skill",
  "subagent",
  "todowrite",
  "webfetch",
  "websearch",
  "*_*",
];

const WEB_SEARCHES = ["exa", "firecrawl", "opencode", "parallel", "perplexity", "tavily"];

const PROVIDER_NAMES = new Map([
  ["azure-cognitive-services", "azure"],
  ["google-vertex-anthropic", "google-vertex"],
]);

/** In OpenCode's order: tools that are on or off, then the rules by name, then their list. */
const rulesIn = (said: Readonly<Record<string, unknown>>) => {
  const { permission, permissions, tools } = said;
  return [
    ...Object.entries(recordOf(tools)).flatMap(([action, on]) =>
      typeof on === "boolean" ? [{ action, resource: "*", effect: on ? "allow" : "deny" }] : [],
    ),
    ...(typeof permission === "string"
      ? [{ action: "*", resource: "*", effect: permission }]
      : Object.entries(recordOf(permission)).flatMap(([action, value]) =>
          typeof value === "string"
            ? [{ action, resource: "*", effect: value }]
            : Object.entries(recordOf(value)).map(([resource, effect]) => ({
                action,
                resource,
                effect,
              })),
        )),
    ...listOf(permissions).map(recordOf),
  ];
};

/** As OpenCode reads `*` and `?`. A last ` *` may be missing, and case never counts here. */
const wildcard = (pattern: string) => {
  const said = pattern
    .replaceAll("\\", "/")
    .replaceAll(/[$()+.[\\\]^{|}]/gu, "\\$&")
    .replaceAll("*", ".*")
    .replaceAll("?", ".");
  return new RegExp(`^${said.endsWith(" .*") ? `${said.slice(0, -3)}( .*)?` : said}$`, "isu");
};

/** The tools of a connected server, or of the servers that a name with `*` stands for. */
const toolsOfServer = (name: string) =>
  `${name.includes("{file:") ? name : name.replaceAll(/[^a-zA-Z0-9_*-]/gu, "_")}_*`;

/**
 * The last entry about a server counts: so a project switches off one that the person uses. A file
 * may name servers in `mcp` and in `mcp.servers`; there may be one that is called `servers`.
 */
const serversOff = (files: ReadonlyArray<Readonly<Record<string, unknown>>>) => {
  const servers = new Map(
    files.flatMap(({ mcp }) => {
      const { servers: named, ...others } = recordOf(mcp);
      return Object.entries({
        ...others,
        ...("type" in recordOf(named) ? { servers: named } : recordOf(named)),
      });
    }),
  );
  return [...servers].flatMap(([name, server]) => {
    const { enabled, disabled } = recordOf(server);
    return enabled === false || disabled === true ? [toolsOfServer(name)] : [];
  });
};

/** In OpenCode's order: OpenCode 1's lists of providers, then its trial policies, then the policies. */
const policiesIn = (settings: Readonly<Record<string, unknown>>) => {
  const only = settings.enabled_providers;
  const provider = (effect: "allow" | "deny") => (name: string) => ({
    action: "provider.use",
    resource: PROVIDER_NAMES.get(name) ?? name,
    effect,
  });
  return [
    ...(Array.isArray(only) && (only.length === 0 || textsOf(only).length > 0)
      ? [provider("deny")("*"), ...textsOf(only).map(provider("allow"))]
      : []),
    ...textsOf(settings.disabled_providers).map(provider("deny")),
    ...[...listOf(recordOf(settings.experimental).policies), ...listOf(settings.policies)].flatMap(
      (policy) => {
        const { action, resource, effect } = recordOf(policy);
        return typeof action === "string" && typeof resource === "string"
          ? [{ action, resource, effect }]
          : [];
      },
    ),
  ];
};

/** Before OpenCode had policies for servers and skills, `integration.use` named them. */
const policyNamed = (policy: ReturnType<typeof policiesIn>[number]) => {
  const [, kind, resource = ""] = /^(mcp|skill):(.*)$/su.exec(policy.resource) ?? [];
  return policy.action === "integration.use" && kind !== undefined
    ? { ...policy, action: `${kind}.use`, resource }
    : policy;
};

/** A policy about tools, servers, skills or web searches as a rule for every agent. */
const ruleOfPolicy = ({ action, resource, effect }: ReturnType<typeof policiesIn>[number]) => {
  if (effect !== "deny") return [];
  const rule = (tool: string, about: string, asks: "ask" | "deny" = "deny") => ({
    action: tool,
    resource: about,
    effect: asks,
  });
  const [, tool = resource, about = "*"] = /^([^:]*):(.*)$/su.exec(resource) ?? [];
  switch (action) {
    case "tool.use":
      return [rule(tool, about)];
    case "experimental.tool.auto":
      return [rule(tool, about, "ask")];
    case "mcp.use":
      return [rule(toolsOfServer(resource), "*")];
    case "skill.use":
      return [rule("skill", resource)];
    // Nabla cannot tell which one OpenCode would search with.
    case "integration.use":
    case "websearch.use":
      return WEB_SEARCHES.some((name) => wildcard(resource).test(name))
        ? [rule("websearch", "*")]
        : [];
    default:
      return [];
  }
};

/**
 * What a project's settings refuse or ask about, for a chat on the server that does not read them.
 * `files` stand in OpenCode's order. What they allow is left out: that is for the person to say.
 */
export const projectLimitsIn = (
  files: ReadonlyArray<unknown>,
  placeOf: (resource: string) => string,
): ProjectLimits => {
  const read = files.map(recordOf);
  // OpenCode takes what all files say about everybody first, and then what they say of an agent.
  const all = [
    ...read.map((settings) => [undefined, settings] as const),
    ...read.flatMap((settings) =>
      Object.entries({
        ...recordOf(settings.agent),
        ...recordOf(settings.mode),
        ...recordOf(settings.agents),
      }),
    ),
  ].flatMap(([agent, said]) =>
    rulesIn(recordOf(said)).flatMap(({ action, resource, effect }) =>
      typeof action === "string" && typeof resource === "string"
        ? [
            {
              agent,
              action: ACTION_NAMES.get(action) ?? action,
              resource: placeOf(resource),
              effect,
            },
          ]
        : [],
    ),
  );
  // Of the policies the file that OpenCode reads first has the last word.
  const policies = read.toReversed().flatMap(policiesIn).map(policyNamed);
  const nameOf = (rule: Pick<ProjectRule, "agent" | "action">, resource: string) =>
    [rule.agent ?? "", rule.action, resource].join("\n");
  // A later rule about the same thing, or about everything, replaces the earlier one.
  const last = new Map(all.map((rule, at) => [nameOf(rule, rule.resource), at]));
  const rules = all.flatMap(({ effect, ...rule }, at): ReadonlyArray<ProjectRule> => {
    if (
      (effect !== "ask" && effect !== "deny") ||
      last.get(nameOf(rule, rule.resource)) !== at ||
      (last.get(nameOf(rule, "*")) ?? -1) > at
    ) {
      return [];
    }
    // "Nothing but reading": then the person's own rules say what may be read.
    const spared = READING_TOOLS.filter((action) => {
      const later = last.get(nameOf({ ...rule, action }, "*")) ?? -1;
      return later > at && all[later]?.effect === "allow";
    });
    return rule.action === "*" && rule.resource === "*" && spared.length > 0
      ? EVERY_TOOL.filter((action) => !spared.includes(action)).map((action) => ({
          ...rule,
          action,
          effect,
        }))
      : [{ ...rule, effect }];
  });
  const held = policies.flatMap(ruleOfPolicy);
  return {
    rules,
    held: [
      ...held.filter(({ effect }) => effect === "ask"),
      ...held.filter(({ effect }) => effect === "deny"),
      ...serversOff(read).map((action) => ({ action, resource: "*", effect: "deny" as const })),
    ],
    providers: policies.filter(
      ({ action }) => action === "provider.use" || action === "integration.use",
    ),
  };
};

/** Why a model cannot be used where the project's settings stay out, but rule its provider out. */
export const providerRuledOut = (rules: ReadonlyArray<ProviderRule>, provider: string) => {
  const refused = (kind: string, name: string) =>
    rules.findLast(({ action, resource }) => action === kind && wildcard(resource).test(name))
      ?.effect === "deny";
  // Nabla does not know the account behind a provider, so none of those named may be refused.
  const accounts = ["", "#", ...rules.map(({ resource }) => /#.*$/su.exec(resource)?.[0] ?? "")];
  return refused("provider.use", provider) ||
    accounts.some((account) => refused("integration.use", provider + account))
    ? `This project's settings rule out ${provider}. Choose another model, or trust the project.`
    : undefined;
};

const covers = (one: string, other: string) =>
  !one.includes("?") && wildcard(one).test(other.replaceAll("\\", "/"));
const mayMeet = (one: string, other: string) =>
  covers(one, other) || covers(other, one) || (/[*?]/u.test(one) && /[*?]/u.test(other));

/**
 * What stands behind a project's `questions`, so that they open nothing. `before` is every rule
 * that stood until then: from its first refusal on it is laid again. What it allows there is asked
 * about where the project wants that.
 */
export const refusedAgain = (
  before: ReadonlyArray<Permission.Rule>,
  questions: ReadonlyArray<Permission.Rule>,
): ReadonlyArray<Permission.Rule> => {
  const from = before.findIndex(({ effect }) => effect === "deny");
  if (from === -1 || questions.length === 0) return [];
  return before.slice(from).flatMap((entry): ReadonlyArray<Permission.Rule> => {
    const met = questions.filter(
      ({ action, resource }) =>
        entry.effect === "allow" &&
        mayMeet(entry.action, action) &&
        mayMeet(entry.resource, resource),
    );
    if (met.length === 0) return [entry];
    return met.every(
      ({ action, resource }) => covers(entry.action, action) && covers(entry.resource, resource),
    )
      ? [entry, ...met]
      : [{ ...entry, effect: "ask" }];
  });
};

const NOTHING_THERE: ReadonlySet<string> = new Set(["BadResource", "NotFound"]);
const isNothingThere = (error: PlatformError.PlatformError) => NOTHING_THERE.has(error.reason._tag);

/** Every file at or under some places, up to a number of them. */
const filesUnder = Effect.fnUntraced(function* (
  places: ReadonlyArray<string>,
  staysHere: (place: string) => Effect.Effect<boolean>,
) {
  const fileSystem = yield* FileSystem.FileSystem;
  const paths = yield* Path.Path;
  /** Without `info`: Nabla could not look at it, or a link there leads to another computer. */
  const files: Array<{ place: string; info: FileSystem.File.Info | undefined }> = [];
  const lookAt = Effect.fnUntraced(
    function* (place: string) {
      const info = (yield* staysHere(place)) ? yield* fileSystem.stat(place) : undefined;
      if (info?.type !== "Directory") {
        files.push({ place, info });
        return [];
      }
      return (yield* fileSystem.readDirectory(place))
        .filter((name) => !NOT_SETTINGS.has(name))
        .toSorted()
        .map((name) => paths.join(place, name));
    },
    (effect, place) =>
      effect.pipe(
        Effect.catch((error) =>
          Effect.sync((): Array<string> => {
            if (!isNothingThere(error)) files.push({ place, info: undefined });
            return [];
          }),
        ),
      ),
  );
  let left = MAX_SETTINGS_FILES;
  let level = [...new Set(places)];
  while (level.length > 0 && left > 0) {
    const next = yield* Effect.forEach(level.slice(0, left), lookAt, { concurrency: 16 });
    const notSeen = level.slice(left);
    left -= level.length;
    level = [...notSeen, ...next.flat()];
  }
  return { files, isWhole: level.length === 0 };
});

const foldersUpFrom = (paths: Path.Path, directory: string) => {
  const folders = [directory];
  for (let at = directory; paths.dirname(at) !== at; at = paths.dirname(at)) {
    folders.push(paths.dirname(at));
  }
  return folders;
};

const homeOf = (environment: NodeJS.ProcessEnv) => {
  const home = environment.USERPROFILE ?? environment.HOME;
  return home?.trim() ? Effect.succeed(home) : HostProcess.HomeDirectory;
};

const decodeFront = Schema.decodeUnknownOption(fromYaml(Schema.Unknown));
const FRONT = /^\s*---[ \t]*\r?\n(?:([\s\S]*?)\r?\n)?---[ \t]*(?:\r?\n|$)/u;
const FRONT_LINE = /^([\w.-]+:)[ \t]+(\S[^\r\n]*)/gmu;
// A value that YAML reads as it stands: in quotes or brackets, a comment, or a text that goes on.
const WHOLE_VALUE =
  /^(?:"[^\r\n]*"|'[^\r\n]*'|\[[^\r\n]*\]|\{[^\r\n]*\}|[|>][+\-\d]{0,2}(?:[ \t]+#[^\r\n]*)?|#[^\r\n]*)$/u;

/**
 * The front matter of a Markdown file. As OpenCode does, it is read once more with its plain values
 * in quotes, because many a description holds a colon. Missing: it cannot be read, and may refuse
 * something.
 */
const frontOf = (text: string) => {
  const found = FRONT.exec(text);
  const front = found?.[1] ?? "";
  // OpenCode's reader takes in another table here, and this one does not.
  if (/(?:^|[\s,?{])["']?<<["']?\s*:/u.test(front)) return undefined;
  const quoted = front.replaceAll(FRONT_LINE, (line, name: string, value: string) =>
    WHOLE_VALUE.test(value.trimEnd()) ? line : `${name} ${JSON.stringify(value.trimEnd())}`,
  );
  for (const said of found === null ? [] : [front, quoted]) {
    const read = decodeFront(said);
    if (Option.isSome(read)) return recordOf(read.value);
  }
  const words = found === null ? text : front;
  return text.trimStart().startsWith("---") && /permission|tools|\\[xu][0-9a-f]/iu.test(words)
    ? undefined
    : {};
};

/** A link may lead to a device or a pipe, which never comes to an end. */
const isReadable = (info: FileSystem.File.Info | undefined) =>
  info?.type === "File" && info.size <= MAX_SETTINGS_BYTES;

const notRead = (what: string) =>
  new NablaHarnessStartError({
    reason: `Nabla could not read ${what}. Fix it, or trust the project.`,
    retryable: false,
  });

/**
 * Reads what a project refuses as OpenCode 2 does: the files of all its folders from the outermost
 * in, then the `.opencode` folders with the agents written there. OpenCode does not start where
 * Nabla cannot read one of them.
 */
export const readProjectLimits = Effect.fn("nablaFolders.readProjectLimits")(function* (
  directory: string,
  environment: NodeJS.ProcessEnv,
) {
  const fileSystem = yield* FileSystem.FileSystem;
  const paths = yield* Path.Path;
  const homeFolder = yield* homeOf(environment);
  const onWindows = (yield* HostProcess.Platform) === "win32";
  const folders = foldersUpFrom(paths, directory).toReversed();
  const staysHere = yield* linksStayHere(folders);

  /** OpenCode puts the person's home and environment into a project's settings as it reads them. */
  const placeOf = (resource: string) => {
    const [, name] = /^(~|\$HOME)(?=$|[\\/])/u.exec(resource) ?? [];
    return name === undefined ? resource : paths.join(homeFolder, resource.slice(name.length));
  };
  /** Windows knows a variable in any case, and Node hands on the first of two spellings. */
  const variable = (name: string) => {
    if (!onWindows) return environment[name];
    const wanted = name.toUpperCase();
    const spelled = Object.keys(environment).toSorted();
    return environment[spelled.find((other) => other.toUpperCase() === wanted) ?? name];
  };
  const settingsIn = Effect.fnUntraced(function* (folder: string, name: string) {
    const unread = notRead(`this project's ${name}`);
    const place = paths.join(folder, name);
    const { files } = yield* filesUnder([place], staysHere);
    const file = files.find((found) => found.place === place);
    if (file === undefined) return [];
    if (!isReadable(file.info)) return yield* unread;
    const text = (yield* fileSystem
      .readFileString(place)
      .pipe(Effect.mapError(() => unread))).replaceAll(/\{env:([^}]+)\}/gu, (_, wanted: string) =>
      JSON.stringify(variable(wanted) ?? "").slice(1, -1),
    );
    const settings = decodeProjectSettings(text);
    // OpenCode passes over broken settings, but fills in the texts of other files first.
    if (Option.isNone(settings) && text.includes("{file:")) return yield* unread;
    return Option.toArray(settings);
  });
  const agentsIn = Effect.fnUntraced(function* (folder: string, name: string) {
    const unread = notRead(`the files in this project's ${name}`);
    const top = paths.join(folder, name);
    const { files, isWhole } = yield* filesUnder([top], staysHere);
    if (!isWhole || files.some(({ info }) => info === undefined)) return yield* unread;
    return yield* Effect.forEach(
      files.filter(({ place }) => /\.md$/iu.test(place)),
      Effect.fnUntraced(function* ({ place, info }) {
        const front = isReadable(info)
          ? frontOf(yield* fileSystem.readFileString(place).pipe(Effect.mapError(() => unread)))
          : undefined;
        if (front === undefined) return yield* unread;
        // An agent is called after its file, and since OpenCode 2.6 after the name written in it.
        const called = paths.relative(top, place).slice(0, -3).replaceAll(paths.sep, "/");
        const names = typeof front.name === "string" ? [called, front.name] : [called];
        return { agents: Object.fromEntries(names.map((agent) => [agent, front])) };
      }),
      { concurrency: 16 },
    );
  });

  const files = yield* Effect.all(
    [
      ...folders.flatMap((folder) => SETTINGS_NAMES.map((name) => settingsIn(folder, name))),
      ...folders.flatMap((folder) => [
        ...SETTINGS_NAMES.map((name) => settingsIn(folder, `.opencode/${name}`)),
        ...AGENT_FOLDERS.map((name) => agentsIn(folder, `.opencode/${name}`)),
      ]),
    ],
    { concurrency: 16 },
  );
  const limits = projectLimitsIn(files.flat(), placeOf);
  // Nabla does not read the other files that a refusal takes its words from. (A policy's words are
  // taken apart at their colon.)
  if (encodeSettings({ ...limits }).includes("{file")) {
    return yield* notRead("what this project's OpenCode settings refuse");
  }
  return limits;
});

/**
 * The folder in which OpenCode writes a short text, as `folderToRead`. A provider that the project
 * rules out gets no text about it.
 */
export const folderToWriteIn = Effect.fn("nablaFolders.folderToWriteIn")(
  function* <Nobodys extends string | undefined>(
    trust: Trust,
    { cwd }: Pick<TextGenerationError, "operation"> & { readonly cwd: string },
    nobodys: Nobodys,
    provider: string,
  ) {
    const folder = yield* folderToRead(trust, cwd, nobodys);
    if (folder === cwd) return folder;
    const { providers } = yield* readProjectLimits(cwd, yield* HostProcess.Environment);
    const reason = providerRuledOut(providers, provider);
    if (reason !== undefined) {
      return yield* new NablaHarnessStartError({ reason, retryable: false });
    }
    return folder;
  },
  (writing, _trust, { operation }) =>
    writing.pipe(
      Effect.mapError(
        (cause) => new TextGenerationError({ operation, detail: cause.reason, cause }),
      ),
    ),
);

export interface RunningServer {
  readonly url: string;
  readonly api: OpenCode2Client.OpenCode2Api;
}

export interface SecondServer {
  /** Starts the server unless it runs, and keeps it while `use` runs. */
  readonly use: <A, E, R>(
    use: (server: RunningServer) => Effect.Effect<A, E, R>,
  ) => Effect.Effect<A, E | OpenCodeRuntime.OpenCodeRuntimeError, R>;
  readonly running: Effect.Effect<RunningServer | undefined>;
}

/** Where one run works. Its requests about that folder follow it. */
export interface Entry {
  readonly directory: string;
  readonly side: Side;
  /** Another key: OpenCode reads the folder anew, so lists read from it before are old. */
  readonly key: string;
  /** The limits of a project whose settings stay out. */
  readonly limits: ProjectLimits;
}

export const CurrentEntry = Context.Reference<Entry | undefined>(
  "@nabla-engine/provider-opencode/server/nablaFolders/CurrentEntry",
  { defaultValue: () => undefined },
);

export type Enter = (input: {
  /** The chat's own folder where this is missing. */
  readonly directory: string | undefined;
  readonly chat?: string | undefined;
  /** Work of this chat still runs, so it stays on the server that runs it. */
  readonly busy?: boolean | undefined;
}) => Effect.Effect<Entry, OpenCodeRuntime.OpenCodeRuntimeError | NablaHarnessStartError>;

type StreamFailure = Stream.Error<Effect.Success<OpenCode2Client.OpenCode2Api["events"]>>;

/** The folders that a server has looked through, as its events tell. */
interface Scans {
  /** Done when those events arrive, or false when they cannot. */
  readonly listening: Deferred.Deferred<boolean>;
  readonly folders: SubscriptionRef.SubscriptionRef<ReadonlyArray<string>>;
  /** Folders for whose scan a list waits. */
  readonly awaited: Set<string>;
}

// OpenCode 2.6 answers these at once. Until it has looked through a folder they hold only what
// OpenCode brings itself: no project's skill, and no refusal that a person wrote for its agents.
const LIST_PATH = /^\/api\/(?:agent|command|mcp|model|provider|skill)$/u;
const SCAN_TIMEOUT = "10 seconds";

/** What a request is about, read from its address and its body. */
interface Asked {
  readonly method: string;
  /** Everything before `/api/`, and everything from there on. */
  readonly base: string;
  readonly tail: string;
  readonly path: string;
  readonly chat: string | undefined;
  /** What follows the chat's id in the path. */
  readonly rest: string;
  readonly shell: string | undefined;
  readonly folder: string | undefined;
}

const CHAT_PATH =
  /^\/api\/(?:experimental\/)?session\/(?!(?:active|stats|import)$)([^/]+)\/?(.*)$/u;
const SHELL_PATH = /^\/api\/shell\/([^/]+)/u;
const ACTIVE_PATH = "/api/session/active";

const decodeFolders = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Struct({
      directory: Schema.optional(Schema.String),
      location: Schema.optional(Schema.Struct({ directory: Schema.optional(Schema.String) })),
    }),
  ),
);

const readRequest = (request: HttpClientRequest.HttpClientRequest): Asked | undefined => {
  const at = request.url.indexOf("/api/");
  if (at < 0) return undefined;
  const tail = request.url.slice(at);
  const [path = "", query = ""] = tail.split("?", 2);
  const params = new URLSearchParams(query);
  for (const [name, value] of request.urlParams) params.append(name, String(value));
  const [, chat = params.get("sessionID") ?? undefined, rest = ""] = CHAT_PATH.exec(path) ?? [];
  // A new chat and a chat that moves name their folder in the body.
  const { body } = request;
  const said =
    body._tag === "Uint8Array" && (path === "/api/session" || rest === "move")
      ? Option.getOrUndefined(decodeFolders(body.text ?? new TextDecoder().decode(body.body)))
      : undefined;
  return {
    method: request.method,
    base: request.url.slice(0, at),
    tail,
    path,
    chat,
    rest,
    shell: SHELL_PATH.exec(path)?.[1],
    folder: params.get("location[directory]") ?? said?.location?.directory ?? said?.directory,
  };
};

// Measured with OpenCode 2.6.7: these act on the stored chat, or stop what it runs. Every other
// request about a chat may read its folder's settings.
const STORED: Readonly<Record<string, RegExp>> = {
  GET: /^(?!diff$)/u,
  PATCH: /^$/u,
  PUT: /^instructions\/entries\//u,
  POST: /^(?:agent|model|interrupt)$/u,
  DELETE: /^(?:$|(?:inbox|instructions\/entries)\/)/u,
};
const readsNoSettings = (asked: Asked) => STORED[asked.method]?.test(asked.rest) === true;

/** OpenCode's answer about something that a server which does not run cannot have. */
const nothingThere = (asked: Asked) => {
  const missing = (_tag: string, about: Readonly<Record<string, string>>) =>
    Response.json({ _tag, ...about, message: "It is not there any more." }, { status: 404 });
  if (asked.shell !== undefined) return missing("ShellNotFoundError", { id: asked.shell });
  const [, kind, id = ""] = /^(permission|form)\/([^/]+)/u.exec(asked.rest) ?? [];
  if (kind === "permission") return missing("PermissionNotFoundError", { requestID: id });
  if (kind === "form") return missing("FormNotFoundError", { id });
  return asked.method === "DELETE" && asked.chat === undefined
    ? new Response(null, { status: 204 })
    : undefined;
};

const Chats = Schema.Struct({ data: Schema.Record(Schema.String, Schema.Unknown) });
const ChatFolder = Schema.Struct({
  data: Schema.Struct({ location: Schema.Struct({ directory: Schema.String }) }),
});
const LoadedFolders = Schema.Array(Schema.Struct({ directory: Schema.String }));

const EVICT_TIMEOUT = "10 seconds";
// Answers that let a project start are kept this long, for lists that are read together.
const ANSWER_TTL = "2 seconds";
const MAX_KNOWN_SHELLS = 2_000;

// What OpenCode reads in a folder and in every folder above it.
const SETTINGS_NAMES = ["opencode.json", "opencode.jsonc"];
const AGENT_FOLDERS = ["agent", "agents", "mode", "modes"];
const PROJECT_SETTINGS = [
  "opencode.json",
  "opencode.jsonc",
  "AGENTS.md",
  "CLAUDE.md",
  ".opencode",
  ".claude/skills",
  ".agents/skills",
];
// Written by a package manager when OpenCode starts a plugin.
const NOT_SETTINGS = new Set(["node_modules", ".gitignore", "package-lock.json", "bun.lock"]);
const MAX_SETTINGS_FILES = 2_000;
const MAX_SETTINGS_BYTES = 1024 * 1024;
const NO_LIMITS: ProjectLimits = { rules: [], held: [], providers: [] };

export const make = Effect.fn("nablaFolders.make")(function* (input: {
  readonly trust: Trust;
  /** The engine's own folder, which is nobody's project. */
  readonly ownFolder: string;
  readonly environment: NodeJS.ProcessEnv;
  /** Missing for a server that the person runs: Nabla cannot start that one without settings. */
  readonly second: SecondServer | undefined;
}) {
  const { second } = input;
  const fileSystem = yield* FileSystem.FileSystem;
  const paths = yield* Path.Path;
  const homeFolder = yield* homeOf(input.environment);
  const onDisk = Context.make(FileSystem.FileSystem, fileSystem).pipe(
    Context.add(Path.Path, paths),
  );

  const same = (left: string, right: string) => paths.relative(left, right) === "";
  const answers = yield* Cache.makeWith(
    (directory: string) =>
      same(directory, input.ownFolder) ? Effect.undefined : input.trust.answerFor(directory),
    {
      capacity: 256,
      timeToLive: (exit) =>
        Exit.isSuccess(exit) && folderStart(exit.value, "opencode") !== "without" ? ANSWER_TTL : 0,
    },
  );
  /** The server on which a chat last ran, or on which its next run starts. */
  const homes = new Map<string, Side>();
  const shells = new Map<string, Side>();
  /** Chats that finish their work on the usual server after their folder's settings changed. */
  const staying = new Set<string>();
  const listeners = new Set<
    (server: RunningServer) => Effect.Effect<void, HttpClientError.HttpClientError>
  >();
  const stamps = new Map<string, string>();
  const scope = yield* Effect.scope;
  const usualServers = new Map<string, RunningServer>();
  const scansAt = new Map<string, Scans>();
  const starting = yield* Semaphore.make(1);

  const without = (folders: ReadonlyArray<string>, directory: string) =>
    folders.filter((folder) => !same(folder, directory));
  const setScanned = ({ awaited, folders }: Scans, directories: ReadonlyArray<string>) =>
    SubscriptionRef.update(folders, (known) => {
      for (const directory of directories) awaited.delete(directory);
      return [...directories.reduce(without, known), ...directories];
    });
  const forgetScan = ({ awaited, folders }: Scans, directory: string) =>
    SubscriptionRef.update(folders, (known) => {
      awaited.delete(directory);
      return without(known, directory);
    });

  /**
   * Follows the scans of a server. It comes before the first request that may load a folder there,
   * because OpenCode tells the end of a scan once, as `command.updated` and `skill.updated`.
   */
  const scansOf = Effect.fnUntraced(function* ({ url, api }: RunningServer) {
    const known = scansAt.get(url);
    if (known !== undefined) return known;
    const scans: Scans = {
      listening: yield* Deferred.make<boolean>(),
      folders: yield* SubscriptionRef.make<ReadonlyArray<string>>([]),
      awaited: new Set(),
    };
    scansAt.set(url, scans);
    const half = new Set<string>();
    const heard = (event: {
      readonly type: string;
      readonly location?: { readonly directory?: string } | undefined;
    }) => {
      const directory = event.location?.directory;
      if (directory === undefined) return Effect.void;
      const other = event.type === "command.updated" ? "skill.updated" : "command.updated";
      switch (event.type) {
        case "location.shutdown":
          half.delete(`command.updated ${directory}`);
          half.delete(`skill.updated ${directory}`);
          return forgetScan(scans, directory);
        case "command.updated":
        case "skill.updated":
          if (half.delete(`${other} ${directory}`)) return setScanned(scans, [directory]);
          half.add(`${event.type} ${directory}`);
      }
      return Effect.void;
    };
    yield* api.events.pipe(
      // What the person's own server loaded before, it has looked through.
      Effect.tap(() =>
        api.client.debug.location.list().pipe(
          Effect.flatMap((loaded) =>
            setScanned(
              scans,
              loaded.map(({ directory }) => directory),
            ),
          ),
          Effect.timeout("2 seconds"),
          Effect.ignore,
        ),
      ),
      Effect.tap(() => Deferred.succeed(scans.listening, true)),
      Effect.flatMap(Stream.runForEach(heard)),
      Effect.scoped,
      Effect.ignore,
      Effect.ensuring(
        Effect.suspend(() => {
          scansAt.delete(url);
          return Deferred.succeed(scans.listening, false);
        }),
      ),
      Effect.forkIn(scope),
    );
    return scans;
  }, starting.withPermit);

  /** Asks a server, and asks again for a list that it gave before it had looked through the folder. */
  const askOn = Effect.fnUntraced(function* <E, R>(
    server: RunningServer | undefined,
    { chat, folder, method, path }: Asked,
    ask: Effect.Effect<HttpClientResponse.HttpClientResponse, E, R>,
  ) {
    if (server === undefined || (chat === undefined && folder === undefined)) return yield* ask;
    const scans = yield* scansOf(server);
    const listening = yield* Deferred.await(scans.listening);
    if (!listening || folder === undefined || method !== "GET" || !LIST_PATH.test(path)) {
      return yield* ask;
    }
    const directory = paths.resolve(folder);
    const isScanned = (folders: ReadonlyArray<string>) =>
      folders.some((known) => same(known, directory));
    if (isScanned(yield* SubscriptionRef.get(scans.folders))) return yield* ask;
    const first = yield* ask;
    if (first.status !== 200) return first;
    yield* first.text.pipe(Effect.ignore);
    if (!scans.awaited.has(directory)) {
      scans.awaited.add(directory);
      yield* Effect.sleep(SCAN_TIMEOUT).pipe(
        Effect.andThen(
          Effect.suspend(() =>
            scans.awaited.has(directory) ? setScanned(scans, [directory]) : Effect.void,
          ),
        ),
        Effect.forkIn(scope),
      );
    }
    yield* SubscriptionRef.changes(scans.folders).pipe(
      Stream.filter(isScanned),
      Stream.take(1),
      Stream.runDrain,
    );
    return yield* ask;
  });

  const note = (side: Side) => (event: OpenCode2Client.OpenCode2StreamEvent) =>
    Effect.sync(() => {
      switch (event.type) {
        case "session.created":
        case "session.execution.started":
          homes.set(event.data.sessionID, side);
          break;
        case "unreadable.execution.started":
          homes.set(event.sessionID, side);
          break;
        case "shell.created":
          shells.set(event.data.info.id, side);
          for (const oldest of shells.keys()) {
            if (shells.size <= MAX_KNOWN_SHELLS) break;
            shells.delete(oldest);
          }
          break;
        case "shell.deleted":
          shells.delete(event.data.id);
          break;
      }
    });

  const sideOfFolder = Effect.fnUntraced(function* (directory: string) {
    const entry = yield* CurrentEntry;
    if (entry !== undefined && same(entry.directory, directory)) return entry.side;
    const answer = yield* Cache.get(answers, paths.resolve(directory));
    return folderStart(answer, "opencode") === "without" ? "without" : "usual";
  });
  /** Nabla cannot start the person's own server without settings, so it asks that one nothing. */
  const leftOut = Effect.fnUntraced(function* (directory: string) {
    if (second !== undefined) return "without" as const;
    return yield* notTrusted(yield* Cache.get(answers, paths.resolve(directory)));
  });

  const route = Effect.fnUntraced(function* (
    client: HttpClient.HttpClient,
    send: Effect.Effect<HttpClientResponse.HttpClientResponse, HttpClientError.HttpClientError>,
    request: HttpClientRequest.HttpClientRequest,
    asked: Asked,
  ) {
    const readJson = <S extends Schema.Top>(schema: S, base: string, path: string) =>
      client
        .get(`${base}${path}`)
        .pipe(
          Effect.flatMap(HttpClientResponse.filterStatusOk),
          Effect.flatMap(HttpClientResponse.schemaBodyJson(schema)),
        );

    // Each server knows only the chats it runs itself.
    if (asked.path === ACTIVE_PATH) {
      const other = second === undefined ? undefined : yield* second.running;
      const response = yield* send;
      if (other === undefined || response.status !== 200) return response;
      const here = yield* HttpClientResponse.schemaBodyJson(Chats)(response);
      const there = yield* readJson(Chats, other.url, ACTIVE_PATH);
      for (const chat of Object.keys(here.data)) homes.set(chat, "usual");
      for (const chat of Object.keys(there.data)) homes.set(chat, "without");
      return HttpClientResponse.fromWeb(
        request,
        Response.json({ data: { ...here.data, ...there.data } }),
      );
    }

    const folderOf = (chat: string) =>
      client.get(`${asked.base}/api/session/${chat}`).pipe(
        Effect.flatMap((response) =>
          response.status === 404
            ? Effect.undefined
            : HttpClientResponse.filterStatusOk(response).pipe(
                Effect.flatMap(HttpClientResponse.schemaBodyJson(ChatFolder)),
                Effect.map(({ data }) => data.location.directory),
              ),
        ),
      );

    // OpenCode keeps a folder loaded while a chat or a background command works in it, so such a
    // chat goes on there with the settings that were allowed when it was loaded.
    const finishesThere = (chat: string, directory: string) =>
      Effect.all([
        readJson(Chats, asked.base, ACTIVE_PATH),
        readJson(LoadedFolders, asked.base, "/api/debug/location"),
      ]).pipe(
        Effect.map(
          ([active, loaded]) =>
            (chat in active.data || staying.has(chat)) &&
            loaded.some((folder) => same(folder.directory, directory)),
        ),
        Effect.orElseSucceed(() => false),
      );

    const sideOf = Effect.fnUntraced(function* () {
      const { chat, folder, shell } = asked;
      const known = shell === undefined ? undefined : shells.get(shell);
      if (known !== undefined) return known;
      if (chat === undefined) {
        return folder === undefined || (yield* sideOfFolder(folder)) === "usual"
          ? "usual"
          : yield* leftOut(folder);
      }
      const current = homes.get(chat);
      if (readsNoSettings(asked)) return current ?? "usual";
      if (current === "without") return current;
      const moves = asked.rest === "move";
      // A chat that moves reads the folder it leaves as well as the one it goes to.
      for (const directory of [yield* folderOf(chat), folder]) {
        if (directory === undefined || (yield* sideOfFolder(directory)) === "usual") continue;
        if (!moves && (yield* finishesThere(chat, directory))) return "usual";
        const side = yield* leftOut(directory);
        if (!moves) homes.set(chat, side);
        return side;
      }
      return "usual";
    });

    if ((yield* sideOf()) === "usual" || second === undefined) {
      return yield* askOn(usualServers.get(asked.base), asked, send);
    }
    // Reading a chat, answering it and stopping something start no server.
    if ((yield* second.running) === undefined) {
      if (asked.chat !== undefined && readsNoSettings(asked)) return yield* send;
      const answer = nothingThere(asked);
      if (answer !== undefined) return HttpClientResponse.fromWeb(request, answer);
    }
    return yield* second.use((server) =>
      // Listening first, so that no event of what this request starts is missed.
      Effect.forEach(Array.from(listeners), (listen) => listen(server), { discard: true }).pipe(
        Effect.andThen(
          askOn(
            server,
            asked,
            client.execute(HttpClientRequest.setUrl(request, `${server.url}${asked.tail}`)),
          ),
        ),
      ),
    );
  });

  /** What the person set for every folder. A link of their own may lead anywhere. */
  const personsFiles = () => {
    const { OPENCODE_CONFIG, OPENCODE_CONFIG_DIR, XDG_CONFIG_HOME } = input.environment;
    return [
      paths.join(XDG_CONFIG_HOME?.trim() || paths.join(homeFolder, ".config"), "opencode"),
      ...PROJECT_SETTINGS.map((name) => paths.join(homeFolder, name)),
      paths.join(homeFolder, ".claude", "CLAUDE.md"),
      ...[OPENCODE_CONFIG, OPENCODE_CONFIG_DIR].flatMap((place) => (place?.trim() ? [place] : [])),
    ];
  };

  /** Names, sizes and times of what OpenCode reads for a folder, and what the person answered. */
  const stampOf = Effect.fnUntraced(function* (directory: string, start: string | undefined) {
    const folders = foldersUpFrom(paths, directory);
    const projects = folders.flatMap((folder) =>
      PROJECT_SETTINGS.map((name) => paths.join(folder, name)),
    );
    const read = yield* Effect.all([
      filesUnder(projects, yield* linksStayHere(folders)),
      filesUnder(personsFiles(), () => Effect.succeed(true)),
    ]);
    const found = read
      .flatMap(({ files }) => files)
      .map(({ place, info }) => {
        const changed = Option.match(info?.mtime ?? Option.none(), {
          onNone: () => 0,
          onSome: Number,
        });
        return [place, info?.size ?? "", changed].join("\n");
      });
    return `${start ?? ""} ${found.length} ${Hash.string(found.toSorted().join("\n\n"))}`;
  }, Effect.provideContext(onDisk));

  /** Has a server read a folder anew on its next use. A folder in which a chat runs stays loaded. */
  const evict = Effect.fnUntraced(function* (
    { client }: OpenCode2Client.OpenCode2Api,
    url: string,
    side: Side,
    directory: string,
  ) {
    const works = yield* Effect.forEach(Object.keys(yield* client.session.active()), (chat) =>
      client.session.get({ sessionID: Session.ID.make(chat) }).pipe(
        Effect.map(({ location }) => same(location.directory, directory)),
        Effect.orElseSucceed(() => true),
      ),
    );
    if (works.includes(true)) return false;
    yield* client.debug.location.evict({ location: { directory } }).pipe(
      Effect.provideService(CurrentEntry, {
        directory,
        side,
        key: "",
        limits: NO_LIMITS,
      }),
      Effect.timeout(EVICT_TIMEOUT),
    );
    const scans = scansAt.get(url);
    if (scans !== undefined) yield* forgetScan(scans, directory);
    return true;
  });

  const isLoaded = ({ client }: OpenCode2Client.OpenCode2Api, directory: string) =>
    client.debug.location.list().pipe(
      Effect.map((folders) => folders.some((folder) => same(folder.directory, directory))),
      Effect.orElseSucceed(() => false),
    );

  const refreshing = yield* Semaphore.make(1);
  /** Drops what the servers read for a folder before its settings, or the answer, changed. */
  const refresh = Effect.fnUntraced(
    function* (api: OpenCode2Client.OpenCode2Api, usual: string, server: string, entry: Entry) {
      const place = `${server}\n${entry.directory}`;
      const known = stamps.get(place);
      if (known !== undefined && known !== entry.key) {
        // The chats that run there go on; the next message after them brings the change.
        if (!(yield* evict(api, server, entry.side, entry.directory))) {
          return { ...entry, key: known };
        }
      }
      stamps.set(place, entry.key);
      // What the project had started on the usual server ends when it is not trusted any more.
      const before = `${usual}\n${entry.directory}`;
      if (entry.side === "without" && stamps.has(before)) {
        if (yield* evict(api, usual, "usual", entry.directory)) stamps.delete(before);
      }
      return entry;
    },
    (effect, _api, _usual, _server, entry) =>
      effect.pipe(
        refreshing.withPermit,
        Effect.catch((cause) =>
          Effect.logWarning("OpenCode did not read a folder's settings again.", { cause }).pipe(
            Effect.as(entry),
          ),
        ),
      ),
  );

  const enterOn = ({ url, api }: RunningServer): Enter =>
    Effect.fn("nablaFolders.enter")(function* ({ directory: asked, chat, busy }) {
      const stored =
        chat === undefined
          ? undefined
          : yield* api.client.session.get({ sessionID: Session.ID.make(chat) }).pipe(
              Effect.map(({ location }) => location.directory),
              Effect.orElseSucceed(() => undefined),
            );
      const directory = paths.resolve(asked ?? stored ?? input.ownFolder);
      // Someone may have answered a moment ago.
      yield* Cache.invalidate(answers, directory);
      const answer = yield* Cache.get(answers, directory);
      // OpenCode reads the folder in which it keeps the chat, also on the way to another one.
      const wanted: Side =
        folderStart(answer, "opencode") === "without" ||
        (stored !== undefined &&
          !same(stored, directory) &&
          folderStart(yield* Cache.get(answers, paths.resolve(stored)), "opencode") === "without")
          ? "without"
          : "usual";
      const current = chat === undefined ? undefined : homes.get(chat);
      // Its work goes on with the settings that were allowed, unless OpenCode would read them anew.
      const stays =
        busy === true &&
        (current === "without" ||
          (current === "usual" && (yield* isLoaded(api, stored ?? directory))));
      const side = stays && current !== undefined ? current : wanted;
      if (side === "without" && second === undefined) return yield* notTrusted(answer);
      if (chat !== undefined) {
        homes.set(chat, side);
        if (side === wanted) staying.delete(chat);
        else staying.add(chat);
      }
      const start = side === "without" ? side : folderStartKey(answer, "opencode");
      const limits =
        side === "without" || wanted === "without"
          ? yield* readProjectLimits(directory, input.environment).pipe(
              Effect.provideContext(onDisk),
            )
          : NO_LIMITS;
      // The person's own server watches its folders itself.
      if (second === undefined) return { directory, side, key: start ?? "", limits };
      const key = yield* stampOf(directory, start);
      const entry: Entry = { directory, side, key, limits };
      if (side !== wanted) return entry;
      return side === "usual"
        ? yield* refresh(api, url, url, entry)
        : yield* second.use((server) => refresh(api, url, server.url, entry));
    });

  /** The events of the usual server, and of the second one from the moment it is needed. */
  const eventsOn = Effect.fn("nablaFolders.eventsOn")(function* (
    api: OpenCode2Client.OpenCode2Api,
  ) {
    const scope = yield* Effect.scope;
    const queue = yield* Queue.unbounded<
      OpenCode2Client.OpenCode2StreamEvent,
      StreamFailure | Cause.Done
    >();
    const follow = (side: Side, from: OpenCode2Client.OpenCode2Api) =>
      from.events.pipe(
        Effect.flatMap((events) =>
          events.pipe(Stream.tap(note(side)), Stream.runIntoQueue(queue), Effect.forkIn(scope)),
        ),
      );
    yield* follow("usual", api);
    if (second !== undefined) {
      const followed = new Set<string>();
      const gate = yield* Semaphore.make(1);
      const listen = (server: RunningServer) =>
        gate.withPermit(
          Effect.suspend(() =>
            followed.has(server.url)
              ? Effect.void
              : follow("without", server.api).pipe(
                  Effect.andThen(
                    // The second server runs as long as someone listens to what it does.
                    second.use(() => Effect.never).pipe(Effect.ignore, Effect.forkIn(scope)),
                  ),
                  Effect.andThen(Effect.sync(() => followed.add(server.url))),
                  Effect.asVoid,
                ),
          ),
        );
      const attach = (server: RunningServer) =>
        listen(server).pipe(Effect.provideService(Scope.Scope, scope));
      yield* Effect.acquireRelease(
        Effect.sync(() => listeners.add(attach)),
        () => Effect.sync(() => listeners.delete(attach)),
      );
      const running = yield* second.running;
      if (running !== undefined) yield* attach(running);
    }
    return Stream.fromQueue(queue);
  });

  return {
    /** Put over the client of the usual server; every request then goes to the right one. */
    through: (client: HttpClient.HttpClient): HttpClient.HttpClient =>
      HttpClient.transform(client, (send, request) => {
        const asked = readRequest(request);
        if (asked === undefined) return send;
        return route(client, send, request, asked).pipe(
          Effect.mapError((cause) =>
            HttpClientError.isHttpClientError(cause)
              ? cause
              : new HttpClientError.HttpClientError({
                  reason: new HttpClientError.TransportError({ request, cause }),
                }),
          ),
        );
      }),
    /** Comes once the usual server is known to be one, and before it is asked about a folder. */
    on: (server: RunningServer) => {
      usualServers.set(server.url, server);
      return { enter: enterOn(server), allEvents: eventsOn(server.api) };
    },
  };
});
