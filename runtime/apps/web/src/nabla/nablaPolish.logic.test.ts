import { describe, expect, it } from "vite-plus/test";

import { nablaBannerLaneInsetEnd } from "./nablaBannerLane";
import { nablaOrgNeedYouInScope } from "./nablaOrgThreads.logic";
import { NABLA_SETTLED_ROWS, nablaSettledDemand } from "./nablaSettledTail";
import { nablaSettledRowState } from "./nablaSettledWaiting";

describe("the organization bar's need-you count", () => {
  const needYou = {
    total: 3,
    byOrg: new Map([
      ["acme", 2],
      ["beta", 1],
    ]),
    elsewhere: 0,
  };

  it("is the organization on screen's own, and the total with All organizations picked", () => {
    expect(nablaOrgNeedYouInScope(needYou, null)).toBe(3);
    expect(nablaOrgNeedYouInScope(needYou, "acme")).toBe(2);
    expect(nablaOrgNeedYouInScope(needYou, "beta")).toBe(1);
    // An organization where nothing waits: no count on the bar; the selector says the rest.
    expect(nablaOrgNeedYouInScope(needYou, "gamma")).toBe(0);
  });
});

describe("the state of a settled row", () => {
  it("says what still goes on in it, and nothing of how it ended", () => {
    for (const status of ["approval", "input", "request"] as const) {
      expect(nablaSettledRowState(status)).toEqual({ word: "Needs you", look: "attention" });
    }
    for (const status of ["working", "preparing"] as const) {
      expect(nablaSettledRowState(status)).toBe("running");
    }
    for (const status of ["waiting", "failed", "limited", "ready"] as const) {
      expect(nablaSettledRowState(status)).toBeNull();
    }
  });
});

describe("the older settled threads two lists ask for", () => {
  const rows = (count: number, name: string) =>
    Array.from({ length: count }, (_, index) => `${name}-${index}`);
  const first = NABLA_SETTLED_ROWS;
  const demand = (
    personal: [number, number],
    organization: [number, number],
    open = [true, true],
  ) =>
    nablaSettledDemand([
      { rows: rows(personal[0], "mine"), count: personal[1], open: open[0]! },
      { rows: rows(organization[0], "org"), count: organization[1], open: open[1]! },
    ]);

  it("lets the lists fill the first rows together, so an empty one reads nothing", () => {
    expect(demand([2, first], [4, first])).toHaveLength(6);
    expect(demand([0, first], [first, first])).toHaveLength(first);
  });

  it("fills a shared Show more request across both sides even when one is empty", () => {
    const next = first + 25;
    expect(demand([next, next], [0, next])).toHaveLength(next);
    expect(demand([0, next], [next, next])).toHaveLength(next);
    expect(demand([next - 2, next], [2, next])).toHaveLength(next);
    expect(demand([next, next], [next, next], [false, false])).toHaveLength(0);
  });

  it("asks for nothing on behalf of a folded list", () => {
    expect(demand([2, first], [4, first], [true, false])).toHaveLength(2);
    expect(demand([3, first + 25], [4, first], [false, true])).toHaveLength(4);
    expect(demand([2, first], [4, first], [false, false])).toHaveLength(0);
  });

  it("fills a list that was opened further on its own", () => {
    expect(demand([3, first + 25], [40, first])).toHaveLength(3);
    expect(demand([40, first], [3, first + 25])).toHaveLength(3);
    // Both opened: the one that falls short, else the one opened further.
    expect(demand([first + 25, first + 25], [2, first + 50])).toHaveLength(2);
    expect(demand([first + 25, first + 25], [first + 50, first + 50])).toHaveLength(first + 50);
  });
});

describe("the chat's banner lane", () => {
  it("ends before the floating thread details card, and where the chat lane ends without one", () => {
    // A 1184px canvas whose card floats at 892 (280 wide, 12 from the right edge).
    expect(
      nablaBannerLaneInsetEnd({ containerWidth: 1184, laneInsetEnd: 0, detailsCardLeft: 892 }),
    ).toBe(304);
    // No card on the canvas (closed, or shown as a popover): the chat lane's own end.
    expect(
      nablaBannerLaneInsetEnd({ containerWidth: 1184, laneInsetEnd: 40, detailsCardLeft: null }),
    ).toBe(40);
    // A chat lane already ending before the card keeps its end.
    expect(
      nablaBannerLaneInsetEnd({ containerWidth: 1184, laneInsetEnd: 400, detailsCardLeft: 892 }),
    ).toBe(400);
  });
});
