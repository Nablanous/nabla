import { describe, expect, it } from "vite-plus/test";

import { makeTestNablaHost } from "../../test/nablaHost";
import { isNablaEmbedded, setNablaEmbedded } from "./nablaEmbedded";
import { openInNabla } from "./nablaOpen";
import { setNablaHost } from "./native/host";

function outsideNablaAfterwards(): Disposable {
  return {
    [Symbol.dispose]: () => {
      setNablaEmbedded(false);
      setNablaHost(null);
    },
  };
}

describe("inside Nabla", () => {
  it("falls back to Agent Hub when an older host declines Providers", () => {
    using _outside = outsideNablaAfterwards();
    const host = makeTestNablaHost();
    host.openPlace.mockReturnValueOnce(false);
    setNablaHost(host);
    setNablaEmbedded(true);
    openInNabla({ place: "agents", providers: true });
    expect(host.openPlace.mock.calls).toEqual([
      [{ place: "agents", providers: true }],
      [{ place: "agents" }],
    ]);
  });

  it("asks Nabla's host for its places only inside Nabla, from the contract's closed lists", () => {
    using _outside = outsideNablaAfterwards();
    expect(isNablaEmbedded()).toBe(false);
    expect(openInNabla({ place: "usage" })).toBe(false);

    const host = makeTestNablaHost();
    setNablaHost(host);
    setNablaEmbedded(true);
    expect(openInNabla({ place: "settings", section: "new-threads" })).toBe(true);
    expect(openInNabla({ place: "agents" })).toBe(true);
    expect(openInNabla({ place: "workspace", action: "create-project" })).toBe(true);
    expect(openInNabla({ place: "usage" })).toBe(true);
    expect(host.openPlace.mock.calls.map(([place]) => place)).toEqual([
      { place: "settings", section: "new-threads" },
      { place: "agents" },
      { place: "workspace", action: "create-project" },
      { place: "usage" },
    ]);
    // A request outside the contract's closed lists never reaches Nabla.
    const forged = { place: "settings", section: "general" } as unknown as Parameters<
      typeof openInNabla
    >[0];
    expect(openInNabla(forged)).toBe(false);
    expect(host.openPlace).toHaveBeenCalledTimes(4);
  });
});
