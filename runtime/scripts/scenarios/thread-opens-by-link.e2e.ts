import { expect } from "e2e";

import { test, WEB } from "./engine.ts";

test(
  "A seeded thread opens by its link and shows its history",
  WEB,
  async ({ engine, app, screen }) => {
    const project = await engine.project("demo");
    const thread = await engine.thread({
      project,
      title: "Earlier work",
      messages: ["first", "second"],
    });
    await engine.open(thread);

    await expect(screen.getByText("second fixture turn complete", { exact: false })).toBeVisible();
    await app.screenshot("thread");
  },
);
