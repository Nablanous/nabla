import type {
  ChatAttachment,
  ModelSelection,
  ProviderDriverKind,
  ServerProvider,
  ServerProviderModel,
} from "@nabla-engine/contracts";
import { resolveSelectableModel } from "@nabla-engine/shared/model";

import { getDisplayModelName } from "../components/chat/providerIconUtils";
import { cn } from "~/lib/utils";

const FALLBACK_MODEL_NAME = "This model";

export interface PictureNoteSource {
  readonly images?: ReadonlyArray<unknown> | undefined;
  readonly preparingImages?: ReadonlyArray<unknown> | undefined;
  readonly queuedAttachments?:
    | ReadonlyArray<{ readonly attachment: Pick<ChatAttachment, "type"> }>
    | null
    | undefined;
}

export interface PictureNoteInput extends PictureNoteSource {
  readonly hasImages?: boolean | undefined;
  readonly provider: ProviderDriverKind;
  readonly model: string | null | undefined;
  readonly models: ReadonlyArray<ServerProviderModel>;
  readonly multipleModelSelections?: ReadonlyArray<ModelSelection> | null | undefined;
  readonly providerStatuses?:
    | ReadonlyArray<Pick<ServerProvider, "instanceId" | "driver" | "models">>
    | undefined;
}

export function hasPictureAttachments(source: PictureNoteSource): boolean {
  return (
    (source.images?.length ?? 0) > 0 ||
    (source.preparingImages?.length ?? 0) > 0 ||
    (source.queuedAttachments?.some((item) => item.attachment.type === "image") ?? false)
  );
}

function findServerModel(
  provider: ProviderDriverKind,
  model: string | null | undefined,
  models: ReadonlyArray<ServerProviderModel>,
): ServerProviderModel | undefined {
  const slug = resolveSelectableModel(provider, model, models);
  if (slug === null) return undefined;
  return models.find((candidate) => candidate.slug === slug);
}

function modelLabel(model: Pick<ServerProviderModel, "slug" | "name" | "subProvider">): string {
  const name = (model.name ?? "").trim();
  if (!name) return FALLBACK_MODEL_NAME;
  return getDisplayModelName({ ...model, name }).trim() || FALLBACK_MODEL_NAME;
}

export function pictureNoteText(input: PictureNoteInput): string | null {
  const hasImages = input.hasImages ?? hasPictureAttachments(input);
  if (!hasImages) return null;

  if (input.multipleModelSelections != null) {
    const blind: Array<string> = [];
    const seen = new Set<string>();
    let unnamed = false;
    for (const selection of input.multipleModelSelections) {
      const provider = input.providerStatuses?.find(
        (candidate) => candidate.instanceId === selection.instanceId,
      );
      if (!provider) continue;
      const row = findServerModel(provider.driver, selection.model, provider.models);
      if (row?.acceptsImages !== false) continue;
      const label = modelLabel(row);
      if (label === FALLBACK_MODEL_NAME) {
        unnamed = true;
      } else if (!seen.has(label)) {
        seen.add(label);
        blind.push(label);
      }
    }
    if (blind.length === 0) return unnamed ? `${FALLBACK_MODEL_NAME} can't see pictures` : null;
    if (blind.length === 1 && !unnamed) return `${blind[0]} can't see pictures`;
    return `${[...blind, ...(unnamed ? ["another model"] : [])].join(", ")} can't see pictures`;
  }

  const row = findServerModel(input.provider, input.model, input.models);
  if (row?.acceptsImages !== false) return null;
  return `${modelLabel(row)} can't see pictures`;
}

export function PictureNote({
  className,
  ...input
}: PictureNoteInput & { readonly className?: string | undefined }) {
  const text = pictureNoteText(input);
  if (text === null) return null;
  return (
    <p
      role="status"
      data-nabla-picture-note="true"
      className={cn("text-xs text-muted-foreground break-words", className)}
    >
      {text}
    </p>
  );
}
