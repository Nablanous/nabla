import {
  resolveDeviceModelId,
  type DeviceAccessorySource,
  type DeviceModelSource,
} from "@nabla-engine/client-runtime/device/model";
import type { DevicePlatform } from "@nabla-engine/contracts";
import { deviceModelTable } from "../../nabla/deviceModelSources";

// Nabla: the models that ship, found by a glob, so a tree without them (scripts/nabla/public-tree.json) still builds.
const { models, keyboard } = deviceModelTable(
  import.meta.glob<string>("./models/*.glb", { query: "?url", import: "default", eager: true }),
);

export function deviceModel(platform: DevicePlatform, name: string): DeviceModelSource | null {
  const id = resolveDeviceModelId(platform, name);
  return id ? (models[id] ?? null) : null;
}

export function deviceKeyboard(
  platform: DevicePlatform,
  name: string,
): DeviceAccessorySource | null {
  return keyboard && resolveDeviceModelId(platform, name) === keyboard.modelId ? keyboard : null;
}
