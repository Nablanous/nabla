import { describe, expect, it } from "vite-plus/test";

import { nablaThreadNeedsPerson, nablaThreadState } from "./nablaThreadState";

describe("nablaThreadState", () => {
  it("says who has to act, what failed and what runs", () => {
    for (const status of ["approval", "input", "request"] as const) {
      expect(nablaThreadState(status)).toEqual({ word: "Needs you", look: "attention" });
      expect(nablaThreadNeedsPerson(status)).toBe(true);
    }
    expect(nablaThreadState("working")).toBe("running");
    expect(nablaThreadState("preparing")).toBe("running");
    expect(nablaThreadState("failed")).toEqual({ word: "Failed", look: "err" });
    expect(nablaThreadState("limited")).toEqual({ word: "Limit reached", look: "attention" });
    expect(nablaThreadState("waiting")).toEqual({ word: "Waiting" });
    expect(nablaThreadNeedsPerson("limited")).toBe(false);
  });

  it("leaves a quiet thread to its time, and names one that came back from a snooze", () => {
    expect(nablaThreadState("ready")).toBeNull();
    expect(nablaThreadState("ready", true)).toEqual({ word: "Woke up", look: "attention" });
    // What the thread waits for says more than that it is back.
    expect(nablaThreadState("approval", true)).toEqual({ word: "Needs you", look: "attention" });
  });
});
