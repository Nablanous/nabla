import { expect, it } from "vite-plus/test";

import { BrowserToolkit } from "../mcp/toolkits/nabla/browserTools.ts";
import { CODEX_LISTED_BROWSER_TOOLS } from "./codexBrowserTools.ts";

it("lists the tool that does a whole job in the browser", () => {
  expect(CODEX_LISTED_BROWSER_TOOLS).toEqual(Object.keys(BrowserToolkit.tools));
});
