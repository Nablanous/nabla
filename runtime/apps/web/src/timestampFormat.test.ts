import { describe, expect, it, vi } from "vite-plus/test";

import { formatDayAwareTimestamp, formatUpcomingTimestamp } from "./timestampFormat";

describe("timestamps in an explicit time zone", () => {
  // 23:00 UTC on July 1 is 7 PM on July 1 in New York, whatever the host zone.
  const now = Date.parse("2026-07-01T23:00:00.000Z");
  const zone = "America/New_York";

  it("picks relative days from the calendar in that zone", () => {
    expect(formatUpcomingTimestamp("2026-07-02T00:30:00.000Z", "12-hour", now, zone)).not.toMatch(
      /tomorrow/,
    );
    expect(formatUpcomingTimestamp("2026-07-02T05:30:00.000Z", "12-hour", now, zone)).toMatch(
      /^tomorrow at /,
    );
    expect(formatDayAwareTimestamp("2026-07-01T03:30:00.000Z", "12-hour", now, zone)).toMatch(
      /^yesterday at /,
    );
  });
});

describe("formatFullTimestamp locale behavior", () => {
  it("preserves undefined browser locale in standalone and passes en-US only when Nabla embedded", async () => {
    const previousWindow = globalThis.window;
    Object.defineProperty(globalThis, "window", {
      value: { desktopBridge: { getSystemLocale: () => "de-DE" } },
      configurable: true,
      writable: true,
    });
    const toLocaleStringSpy = vi.spyOn(Date.prototype, "toLocaleString");
    try {
      vi.resetModules();
      const [{ formatFullTimestamp }, { setNablaEmbedded }] = await Promise.all([
        import("./timestampFormat"),
        import("./nabla/nablaEmbedded"),
      ]);
      try {
        setNablaEmbedded(false);
        formatFullTimestamp("2026-07-01T15:30:00.000Z", "locale");
        expect(toLocaleStringSpy).toHaveBeenLastCalledWith(undefined, undefined);

        formatFullTimestamp("2026-07-01T15:30:00.000Z", "24-hour");
        expect(toLocaleStringSpy).toHaveBeenLastCalledWith(undefined, { hour12: false });

        setNablaEmbedded(true);
        formatFullTimestamp("2026-07-01T15:30:00.000Z", "locale");
        expect(toLocaleStringSpy).toHaveBeenLastCalledWith("en-US", undefined);

        formatFullTimestamp("2026-07-01T15:30:00.000Z", "12-hour");
        expect(toLocaleStringSpy).toHaveBeenLastCalledWith("en-US", { hour12: true });
      } finally {
        setNablaEmbedded(false);
      }
    } finally {
      toLocaleStringSpy.mockRestore();
      if (previousWindow === undefined) {
        Reflect.deleteProperty(globalThis, "window");
      } else {
        Object.defineProperty(globalThis, "window", {
          value: previousWindow,
          configurable: true,
          writable: true,
        });
      }
      vi.resetModules();
    }
  });
});
