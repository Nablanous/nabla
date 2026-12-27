import type { CSSProperties, HTMLAttributes } from "react";
import { expect, it } from "vite-plus/test";

import { render } from "../../test/render";
import { createLiveRegion } from "./useLiveRegion";

type LiveRegion = ReturnType<typeof createLiveRegion>;

// Tailwind's `sr-only`, which the region wears in the app; the test page loads no app CSS.
const SR_ONLY: CSSProperties = {
  position: "absolute",
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: "hidden",
  clip: "rect(0, 0, 0, 0)",
  whiteSpace: "nowrap",
  borderWidth: 0,
};

/** How Nabla's page hides a view it is not showing. */
const HIDDEN_VIEWS: Record<string, HTMLAttributes<HTMLDivElement>> = {
  "display: none": { style: { display: "none" } },
  "visibility: hidden": { style: { visibility: "hidden" } },
  hidden: { hidden: true },
  inert: { inert: true },
  "aria-hidden": { "aria-hidden": true },
};

/** Who picks the region: Chromium, and a browser without `checkVisibility` (Safari before 17.4). */
const BROWSERS: Record<string, (region: LiveRegion, text: string) => void> = {
  checkVisibility: (region, text) => region.announce(text),
  "no checkVisibility": (region, text) => {
    const own = Object.getOwnPropertyDescriptor(Element.prototype, "checkVisibility");
    Object.defineProperty(Element.prototype, "checkVisibility", {
      configurable: true,
      value: undefined,
    });
    try {
      region.announce(text);
    } finally {
      if (own !== undefined) Object.defineProperty(Element.prototype, "checkVisibility", own);
    }
  },
};

const HIDDEN_VIEW_CASES = Object.entries(BROWSERS).flatMap(([browser, announce]) =>
  Object.entries(HIDDEN_VIEWS).map(([how, hidden]) => [how, browser, hidden, announce] as const),
);

function Region({
  attach,
  view,
}: {
  readonly attach: LiveRegion["attach"];
  readonly view: string;
}) {
  return <div data-testid={view} ref={attach} aria-live="polite" style={SR_ONLY} />;
}

function Views({
  attach,
  views,
}: {
  readonly attach: LiveRegion["attach"];
  readonly views: ReadonlyArray<string>;
}) {
  return views.map((view) => <Region key={view} attach={attach} view={view} />);
}

it("keeps speaking through a view that stays mounted when another view drawing the region closes", async () => {
  const region = createLiveRegion();
  // A bare region probe; nothing here navigates.
  await using screen = await render(<Views attach={region.attach} views={["chat", "settings"]} />, {
    router: false,
  });
  await screen.rerender(<Views attach={region.attach} views={["chat"]} />);

  region.announce("Fix the login form finished");
  await expect.element(screen.getByTestId("chat")).toHaveTextContent("Fix the login form finished");
});

it.each(HIDDEN_VIEW_CASES)(
  "speaks through the shown view while the older one is hidden with %s (%s)",
  async (_how, _browser, hidden, announce) => {
    const region = createLiveRegion();
    // A bare region probe; nothing here navigates.
    await using screen = await render(
      <>
        <div {...hidden}>
          <Region attach={region.attach} view="chat" />
        </div>
        <Region attach={region.attach} view="settings" />
      </>,
      { router: false },
    );

    announce(region, "Fix the login form finished");
    await expect
      .element(screen.getByTestId("settings"))
      .toHaveTextContent("Fix the login form finished");
    await expect.element(screen.getByTestId("chat")).toBeEmptyDOMElement();
  },
);
