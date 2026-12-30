// @effect-diagnostics nodeBuiltinImport:off -- Pure synchronous hashing keeps page matching bounded without a runtime dependency.
import * as NodeCrypto from "node:crypto";
import type { ThreadId } from "@nabla-engine/contracts";
import type { HtmlRenderReference } from "@nabla-engine/shared/htmlRender";
import { stableStringify } from "@nabla-engine/shared/relaySigning";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";

import type { McpProviderSessionConfig } from "./mcpSession.ts";

// Other providers may never consume these references.
const MAX_KEPT_HTML_RENDERS = 64;

// Antigravity truncates long HTML arguments to a marked tail of at most 8,000 characters.
const BOUNDED_TEXT_MARKER = "[Earlier output truncated]\n\n";
const KEPT_HTML_END_LENGTH = 8_000;

interface KeptHtmlRender {
  readonly path: string | undefined;
  readonly title: string;
  readonly height: number;
  readonly htmlLength: number;
  readonly htmlHash: string;
  readonly htmlEnd: string;
  readonly reference: HtmlRenderReference;
}

const hash = (text: string) => NodeCrypto.createHash("sha256").update(text).digest("hex");

// Only tools whose cards read a result. Builder cards already use their inputs.
export const CARD_RESULT_TOOLS: ReadonlySet<string> = new Set([
  "nabla_routine_create",
  "nabla_routine_update",
  "nabla_report_problem",
  "nabla_org_message_send",
  "nabla_team_run",
]);

const MAX_CARD_RESULTS = 64;
const MAX_CARD_BYTES = 64 * 1024;
const CardAnswer = Schema.fromJsonString(Schema.Record(Schema.String, Schema.Unknown));
const encodeAnswer = Schema.encodeUnknownOption(CardAnswer);
const decodeAnswer = Schema.decodeUnknownOption(CardAnswer);
type Caller = Pick<McpProviderSessionConfig, "threadId" | "providerSessionId">;
interface CardResults {
  readonly providerSessionId: string;
  readonly answers: Array<{ key: string; json: string; bytes: number }>;
  bytes: number;
}
const cardKey = (tool: string, input: unknown) => hash(stableStringify([tool, input]));

export class McpProviderSessions extends Context.Service<
  McpProviderSessions,
  {
    readonly set: (config: McpProviderSessionConfig) => Effect.Effect<void>;
    readonly read: (threadId: ThreadId) => Effect.Effect<McpProviderSessionConfig | undefined>;
    readonly clear: (threadId: ThreadId) => Effect.Effect<void>;
    readonly enableCardResults: (caller: Caller) => Effect.Effect<void>;
    readonly recordCardResult: (
      caller: Caller,
      tool: string,
      input: unknown,
      output: unknown,
    ) => Effect.Effect<void>;
    readonly takeCardResult: (
      threadId: ThreadId,
      tool: string,
      input: unknown,
    ) => Effect.Effect<typeof CardAnswer.Type | undefined>;
    readonly recordHtmlRender: (
      threadId: ThreadId,
      input: {
        readonly html: string;
        readonly path?: string | undefined;
        readonly title: string;
        readonly height: number;
      },
      reference: HtmlRenderReference,
    ) => Effect.Effect<void>;
    // A reported attachment consumes that exact page; otherwise the oldest page for a path, or a
    // unique inline match.
    readonly takeHtmlRender: (
      threadId: ThreadId,
      input: PageInput,
      reported?: HtmlRenderReference,
    ) => Effect.Effect<HtmlRenderReference | undefined>;
  }
>()("@nabla-engine/provider-core/server/McpProviderSessions") {}

interface PageInput {
  readonly html?: unknown;
  readonly path?: unknown;
  readonly title?: unknown;
  readonly height?: unknown;
}

const matchingPageIndex = (kept: ReadonlyArray<KeptHtmlRender>, input: PageInput): number => {
  const height =
    typeof input.height === "string" && input.height.trim() !== ""
      ? Number(input.height)
      : input.height;
  const sameFrame = (page: KeptHtmlRender) => page.title === input.title && page.height === height;
  const path = input.path;
  // The handler refuses a call with both sources, so it published nothing to recover. Its decoder
  // reads null as an omitted source.
  if (path !== undefined && path !== null && input.html !== undefined && input.html !== null) {
    return -1;
  }
  if (typeof path === "string" && path.length > 0) {
    // An edited file is published again under the same path; completions arrive in publish order.
    return kept.findIndex((page) => page.path === path && sameFrame(page));
  }
  const html = input.html;
  if (typeof html !== "string" || html.length === 0) {
    return -1;
  }
  const htmlHash = hash(html);
  const tail = html.startsWith(BOUNDED_TEXT_MARKER)
    ? html.slice(BOUNDED_TEXT_MARKER.length)
    : undefined;
  const matches = kept.flatMap((page, index) =>
    page.path === undefined &&
    sameFrame(page) &&
    (page.htmlHash === htmlHash ||
      (tail !== undefined &&
        tail.length > 0 &&
        tail.length < page.htmlLength &&
        page.htmlEnd.endsWith(tail)))
      ? [index]
      : [],
  );
  // Identical pages are interchangeable, so repeats are taken in publish order.
  if (matches.length > 1 && matches.every((index) => kept[index]!.htmlHash === htmlHash)) {
    return matches[0]!;
  }
  return matches.length === 1 ? matches[0]! : -1;
};

const make = Effect.gen(function* () {
  const sessions = yield* Ref.make(new Map<ThreadId, McpProviderSessionConfig>());
  const htmlRenders = yield* Ref.make(new Map<ThreadId, ReadonlyArray<KeptHtmlRender>>());
  const cards = new Map<ThreadId, CardResults>();
  return McpProviderSessions.of({
    set: Effect.fn("McpProviderSessions.set")(function* (config) {
      const current = yield* Ref.get(sessions);
      if (current.get(config.threadId)?.providerSessionId !== config.providerSessionId) {
        cards.delete(config.threadId);
        yield* Ref.update(htmlRenders, (kept) => {
          const next = new Map(kept);
          next.delete(config.threadId);
          return next;
        });
      }
      yield* Ref.update(sessions, (current) => new Map(current).set(config.threadId, config));
    }),
    read: Effect.fn("McpProviderSessions.read")(function (threadId) {
      return Ref.get(sessions).pipe(Effect.map((current) => current.get(threadId)));
    }),
    clear: Effect.fn("McpProviderSessions.clear")(function (threadId) {
      return Ref.update(sessions, (current) => {
        cards.delete(threadId);
        const next = new Map(current);
        next.delete(threadId);
        return next;
      }).pipe(
        Effect.andThen(
          Ref.update(htmlRenders, (current) => {
            const next = new Map(current);
            next.delete(threadId);
            return next;
          }),
        ),
      );
    }),
    enableCardResults: Effect.fn("McpProviderSessions.enableCardResults")(function* ({
      threadId,
      providerSessionId,
    }) {
      if ((yield* Ref.get(sessions)).get(threadId)?.providerSessionId !== providerSessionId) return;
      if (!cards.has(threadId)) cards.set(threadId, { providerSessionId, answers: [], bytes: 0 });
    }),
    recordCardResult: Effect.fn("McpProviderSessions.recordCardResult")(
      function (caller, tool, input, output) {
        return Effect.sync(() => {
          const kept = cards.get(caller.threadId);
          if (kept?.providerSessionId !== caller.providerSessionId || !CARD_RESULT_TOOLS.has(tool))
            return;
          const json = Option.getOrUndefined(encodeAnswer(output));
          if (json === undefined) return;
          const bytes = Buffer.byteLength(json);
          if (bytes > MAX_CARD_BYTES) return;
          kept.answers.push({ key: cardKey(tool, input), json, bytes });
          kept.bytes += bytes;
          while (kept.answers.length > MAX_CARD_RESULTS || kept.bytes > MAX_CARD_BYTES) {
            kept.bytes -= kept.answers.shift()!.bytes;
          }
        });
      },
    ),
    takeCardResult: Effect.fn("McpProviderSessions.takeCardResult")(
      function (threadId, tool, input) {
        return Effect.sync(() => {
          const kept = cards.get(threadId);
          if (!kept?.answers.length) return undefined;
          const key = cardKey(tool, input);
          const index = kept.answers.findIndex((answer) => answer.key === key);
          if (index === -1) return undefined;
          const answer = kept.answers.splice(index, 1)[0]!;
          kept.bytes -= answer.bytes;
          return Option.getOrUndefined(decodeAnswer(answer.json));
        });
      },
    ),
    recordHtmlRender: Effect.fn("McpProviderSessions.recordHtmlRender")(
      function (threadId, input, reference) {
        return Ref.update(htmlRenders, (current) =>
          new Map(current).set(
            threadId,
            [
              ...(current.get(threadId) ?? []),
              {
                path: input.path,
                title: input.title,
                height: input.height,
                htmlLength: input.html.length,
                htmlHash: hash(input.html),
                // Copy the tail so its backing storage cannot retain the entire HTML string.
                htmlEnd: Buffer.from(input.html.slice(-KEPT_HTML_END_LENGTH), "utf16le").toString(
                  "utf16le",
                ),
                reference,
              },
            ].slice(-MAX_KEPT_HTML_RENDERS),
          ),
        );
      },
    ),
    takeHtmlRender: Effect.fn("McpProviderSessions.takeHtmlRender")(
      function (threadId, input, reported) {
        return Ref.modify(htmlRenders, (current) => {
          const kept = current.get(threadId) ?? [];
          const index =
            reported === undefined
              ? matchingPageIndex(kept, input)
              : kept.findIndex((page) => page.reference.attachmentId === reported.attachmentId);
          if (index === -1) {
            return [undefined, current];
          }
          const rest = kept.filter((_, keptIndex) => keptIndex !== index);
          const next = new Map(current);
          if (rest.length === 0) {
            next.delete(threadId);
          } else {
            next.set(threadId, rest);
          }
          return [kept[index]!.reference, next];
        });
      },
    ),
  });
});

export const layer = Layer.effect(McpProviderSessions, make);
