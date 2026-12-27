// Nabla: the device view's 3D frames, from the model files that actually ship. The public tree
// (scripts/nabla/public-tree.json) leaves the five Apple-derived models out, so the table is empty
// and the view draws its own body; the keyboard and iPhone Duo's hinge view need a model and go too.
import type {
  DeviceAccessorySource,
  DeviceModelId,
  DeviceModelSource,
} from "@nabla-engine/client-runtime/device/model";

const MODEL_IDS: ReadonlyArray<DeviceModelId> = [
  "iphone-duo",
  "iphone-18-pro",
  "iphone-18-pro-max",
  "ipad-pro-13-m5",
];
const KEYBOARD = { id: "ipad-pro-13-m5-magic-keyboard", modelId: "ipad-pro-13-m5" } as const;

export interface DeviceModelTable {
  readonly models: Readonly<Partial<Record<DeviceModelId, DeviceModelSource>>>;
  readonly keyboard: DeviceAccessorySource | null;
}

/** The models and the keyboard accessory among `urls`, keyed by file path as `import.meta.glob` returns them. */
export function deviceModelTable(urls: Readonly<Record<string, string>>): DeviceModelTable {
  const byName = new Map<string, string>();
  for (const [path, url] of Object.entries(urls)) {
    const name = path
      .split("/")
      .pop()
      ?.replace(/\.glb$/u, "");
    if (name) byName.set(name, url);
  }
  const models: Partial<Record<DeviceModelId, DeviceModelSource>> = {};
  for (const id of MODEL_IDS) {
    const url = byName.get(id);
    if (url !== undefined) models[id] = { id, url };
  }
  const keyboardUrl = byName.get(KEYBOARD.id);
  return {
    models,
    // The keyboard only attaches to its iPad, so it ships only beside that model.
    keyboard:
      keyboardUrl !== undefined && models[KEYBOARD.modelId] !== undefined
        ? { ...KEYBOARD, url: keyboardUrl }
        : null,
  };
}
