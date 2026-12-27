// @effect-diagnostics nodeBuiltinImport:off -- The test compares the shipped models with the tree's own files.
import * as NodeFS from "node:fs";
import * as NodeURL from "node:url";

import { describe, expect, it } from "vite-plus/test";

import { deviceKeyboard, deviceModel } from "../components/device/deviceModels";
import { deviceModelTable } from "./deviceModelSources";

const allModels = {
  "./models/iphone-duo.glb": "/assets/iphone-duo.glb",
  "./models/iphone-18-pro.glb": "/assets/iphone-18-pro.glb",
  "./models/iphone-18-pro-max.glb": "/assets/iphone-18-pro-max.glb",
  "./models/ipad-pro-13-m5.glb": "/assets/ipad-pro-13-m5.glb",
  "./models/ipad-pro-13-m5-magic-keyboard.glb": "/assets/ipad-pro-13-m5-magic-keyboard.glb",
};

describe("device model table", () => {
  it("offers every model and the keyboard when the models ship", () => {
    const table = deviceModelTable(allModels);
    expect(table.models["iphone-duo"]).toEqual({ id: "iphone-duo", url: "/assets/iphone-duo.glb" });
    expect(Object.keys(table.models).toSorted()).toEqual([
      "ipad-pro-13-m5",
      "iphone-18-pro",
      "iphone-18-pro-max",
      "iphone-duo",
    ]);
    expect(table.keyboard).toEqual({
      id: "ipad-pro-13-m5-magic-keyboard",
      modelId: "ipad-pro-13-m5",
      url: "/assets/ipad-pro-13-m5-magic-keyboard.glb",
    });
  });

  it("offers nothing when the models are left out, so the view draws its own body", () => {
    expect(deviceModelTable({})).toEqual({ models: {}, keyboard: null });
    // A keyboard without its iPad has nothing to attach to.
    expect(
      deviceModelTable({
        "./models/ipad-pro-13-m5-magic-keyboard.glb": "/assets/keyboard.glb",
      }).keyboard,
    ).toBeNull();
  });

  it("follows the model files this tree ships", () => {
    const shipped = NodeFS.existsSync(
      NodeURL.fileURLToPath(new URL("../components/device/models/iphone-duo.glb", import.meta.url)),
    );
    const duo = deviceModel("ios", "iPhone Duo");
    const ipad = deviceKeyboard("ios", "iPad Pro 13-inch (M5)");
    if (shipped) {
      expect(duo?.id).toBe("iphone-duo");
      expect(ipad?.modelId).toBe("ipad-pro-13-m5");
    } else {
      expect(duo).toBeNull();
      expect(ipad).toBeNull();
    }
    expect(deviceModel("android", "Pixel 9")).toBeNull();
  });
});
