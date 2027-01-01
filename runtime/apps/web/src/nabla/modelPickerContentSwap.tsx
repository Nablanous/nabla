import {
  ANTIGRAVITY_DEFAULT_MODEL,
  type ProviderDriverKind,
  type ServerProviderModel,
} from "@nabla-engine/contracts";

import { laterPart } from "./laterPart";

type ModelEsque = Pick<ServerProviderModel, "slug" | "name" | "isDefault"> & {
  readonly aliases?: ReadonlyArray<string> | undefined;
  readonly isUnavailable?: boolean | undefined;
};

/** Pure model-selection lookup kept in startup JS while the picker popover UI stays lazy. */
export function resolveModelPickerSelectedModel(input: {
  driverKind: ProviderDriverKind | undefined;
  model: string;
  options: ReadonlyArray<ModelEsque>;
}) {
  if (input.driverKind === "antigravity" && input.model === ANTIGRAVITY_DEFAULT_MODEL) {
    const availableModels = input.options.filter(
      (option) => option.slug !== ANTIGRAVITY_DEFAULT_MODEL && !option.isUnavailable,
    );
    return (
      availableModels.find((option) => option.aliases?.includes(ANTIGRAVITY_DEFAULT_MODEL)) ??
      availableModels.find((option) => option.isDefault)
    );
  }
  return input.options.find((option) => option.slug === input.model);
}

export const ModelPickerContent = laterPart(
  () => import("../components/chat/ModelPickerContent").then((module) => module.ModelPickerContent),
  { ahead: 1 },
);
