import { useEffect } from "react";
import { expect, it, vi } from "vite-plus/test";

import { act, render } from "../../test/render";
import { updateClientSettings } from "../hooks/useSettings";
import { I18nProvider } from "../i18n/I18nProvider";
import { startI18n, whenLocaleReady } from "../i18n/runtime";
import { msg, T, useGT, useMessages } from "./lazyGt";

const SETTINGS = msg("Settings");
const mounted = vi.fn();

function Words() {
  const gt = useGT();
  const m = useMessages();
  useEffect(() => mounted(), []);
  return (
    <p>
      {gt("Choose model")} | {m(SETTINGS)} | {gt("{count} left", { count: 3 })} |{" "}
      <T>No settings found</T>
    </p>
  );
}

const app = (
  <I18nProvider>
    <Words />
  </I18nProvider>
);

it("shows the words as written until another language is asked for, and then in that language", async () => {
  await act(() => updateClientSettings({ language: "en" }));
  startI18n();
  await whenLocaleReady();
  {
    await using screen = await render(app);
    expect(screen.container.textContent).toBe(
      "Choose model | Settings | 3 left | No settings found",
    );
  }

  await act(async () => {
    await updateClientSettings({ language: "ko" });
    await whenLocaleReady();
  });
  mounted.mockClear();
  await using screen = await render(app);
  const text = screen.container.textContent ?? "";
  expect(text.split(" | ")[1]).toBe("설정");
  expect(text).not.toContain("Choose model");
  expect(text).not.toContain("No settings found");
  // The app starts in its language: it is not drawn in English first and then once more.
  expect(mounted).toHaveBeenCalledOnce();
});
