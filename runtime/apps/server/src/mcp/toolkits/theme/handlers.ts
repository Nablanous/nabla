import { OrchestratorMcpFailure } from "@nabla-engine/contracts";
import { THEME_GUIDE } from "@nabla-engine/shared/themeCss";
import { BUILT_IN_THEME_IDS } from "@nabla-engine/shared/themePalettes";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as Struct from "effect/Struct";
import * as EnvironmentTheme from "../../../environmentTheme.ts";
import * as NablaConfig from "../../../nabla/NablaConfig.ts";
import * as ThreadCommandExecutor from "../../../orchestration-v2/ThreadCommandExecutor.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import { unavailable } from "../../threadAccess.ts";
import { ThemeToolkit } from "./tools.ts";

/** Nabla: its shell paints Chat with its own theme (`nabla:theme`), so a theme set here would not show. */
export const NABLA_THEME_OWNED =
  "Inside Nabla, Nabla's own Settings → Appearance sets the theme for Nabla and Chat, so this tool changes nothing the user sees. Tell the user to pick the theme there.";

export const layer = McpToolAccess.toLayer(ThemeToolkit, {
  engine_theme_read: McpToolAccess.reads(({ themeId }) =>
    Effect.gen(function* () {
      const themes = yield* EnvironmentTheme.EnvironmentThemeService;
      const {
        current,
        themes: published,
        theme,
      } = yield* themes.read(themeId).pipe(
        Effect.catchTags({
          EnvironmentThemeRefusedError: (error) =>
            Effect.fail(
              new OrchestratorMcpFailure({ code: "invalid_request", message: error.message }),
            ),
          ServerSettingsError: () => Effect.fail(unavailable()),
        }),
      );
      return {
        current,
        builtIn: BUILT_IN_THEME_IDS,
        published: published.map(({ id, name, css }) => ({ id, name, hasCss: Boolean(css) })),
        ...(theme === undefined ? {} : { theme: Struct.omit(theme, ["id"]) }),
        guide: THEME_GUIDE,
      };
    }),
  ),
  engine_theme_set: McpToolAccess.writesEnvironment(({ themeId, theme, appearance }, check) =>
    Effect.gen(function* () {
      const nabla = yield* Effect.serviceOption(NablaConfig.NablaConfig);
      if (Option.isSome(nabla) && nabla.value.configured) {
        return yield* new OrchestratorMcpFailure({
          code: "invalid_request",
          message: NABLA_THEME_OWNED,
        });
      }
      const input =
        themeId !== undefined
          ? { themeId, theme, appearance }
          : theme === undefined && appearance !== undefined
            ? { appearance }
            : undefined;
      if (input === undefined) {
        return yield* new OrchestratorMcpFailure({
          code: "invalid_request",
          message: "Give `themeId`, `appearance`, or both. `theme` needs a `themeId`.",
        });
      }
      const scope = yield* McpInvocationContext.McpInvocationContext;
      const executor = yield* ThreadCommandExecutor.ThreadCommandExecutor;
      const themes = yield* EnvironmentTheme.EnvironmentThemeService;
      const set = Effect.gen(function* () {
        // The turn may have ended, or the thread's modes changed, while this waited for the lock.
        yield* check;
        yield* themes.apply(input).pipe(
          Effect.catchTags({
            EnvironmentThemeRefusedError: (error) =>
              Effect.fail(
                new OrchestratorMcpFailure({ code: "invalid_request", message: error.message }),
              ),
            EnvironmentThemeNotSelectedError: () => Effect.fail(unavailable()),
          }),
        );
        return {
          ...(themeId === undefined ? {} : { themeId }),
          ...(appearance === undefined ? {} : { appearance }),
          published: theme !== undefined,
        };
      });
      return yield* scope.thread === undefined
        ? set
        : executor.withLock(scope.thread.threadId, set);
    }),
  ),
});
