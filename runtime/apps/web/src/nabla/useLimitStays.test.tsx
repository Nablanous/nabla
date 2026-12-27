import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vite-plus/test";

import { useLimitStays } from "./useLimitStays";

const page = vi.hoisted(() => ({ insideNabla: true }));
vi.mock("./nablaEmbedded", () => ({ useNablaEmbedded: () => page.insideNabla }));

function Shown({ endedAt }: { readonly endedAt: string | null }) {
  return useLimitStays({ completedAt: endedAt }) ? "banner" : "waits";
}
const shown = (endedAt: string | null) => renderToStaticMarkup(<Shown endedAt={endedAt} />);

beforeEach(() => {
  page.insideNabla = true;
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-25T08:00:10.000Z"));
});
afterEach(() => {
  vi.useRealTimers();
});

it("keeps the limit banner back while Nabla looks for the next plan", () => {
  expect(shown("2026-12-25T08:00:09.000Z")).toBe("waits");
  expect(shown("2026-12-25T07:59:00.000Z")).toBe("banner");
  expect(shown(null)).toBe("banner");
});

it("shows it at once where nothing goes on by itself", () => {
  page.insideNabla = false;
  expect(shown("2026-12-25T08:00:09.000Z")).toBe("banner");
});
