import * as Effect from "effect/Effect";

import { BrowserUse } from "../../../nabla/browser/BrowserUse.ts";
import { BrowserUseError } from "../../../nabla/browser/BrowserUseError.ts";
import { assertUploadable } from "../../../nabla/nablaUploads.ts";
import * as McpInvocationContext from "../../McpInvocationContext.ts";
import * as McpToolAccess from "../../McpToolAccess.ts";
import { BrowserToolkit } from "./browserTools.ts";
import { callingTurn } from "./callingTurn.ts";

const handlers = {
  browser_use: McpToolAccess.actsAsCaller((input) =>
    Effect.gen(function* () {
      const scope = yield* McpInvocationContext.requireThreadMcpCapability("preview").pipe(
        Effect.mapError(({ message }) => new BrowserUseError({ detail: message })),
      );
      const files = input.actions?.flatMap(({ upload }) => upload ?? []) ?? [];
      // Before any step: the page and its site get what is in them, and so does the agent (D822).
      if (files.length > 0) yield* assertUploadable(files);
      const browser = yield* BrowserUse;
      const turn = yield* callingTurn(scope);
      const { text, picture } = yield* browser.use({ ...turn, scope }, input);
      return { text, ...(picture === undefined ? {} : { picture }) };
    }),
  ),
} satisfies McpToolAccess.Handlers<typeof BrowserToolkit.tools>;

export const layer = McpToolAccess.toLayer(BrowserToolkit, handlers);
