import {
  ANTIGRAVITY_DEFAULT_MODEL,
  NablaInstanceId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
  type ServerProviderModel,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { hasPictureAttachments, pictureNoteText } from "./PictureNote";

const CODEX = ProviderDriverKind.make("codex");
const OPENCODE = ProviderDriverKind.make("opencode");
const ANTIGRAVITY = ProviderDriverKind.make("antigravity");

const model = (overrides: Partial<ServerProviderModel> = {}): ServerProviderModel => ({
  slug: "deepseek-r1",
  name: "DeepSeek R1",
  isCustom: false,
  capabilities: null,
  ...overrides,
});

const provider = (
  instanceId: ProviderInstanceId,
  driver: ProviderDriverKind,
  models: ReadonlyArray<ServerProviderModel>,
): Pick<ServerProvider, "instanceId" | "driver" | "models"> => ({
  instanceId,
  driver,
  models,
});

describe("pictureNoteText", () => {
  it("names a model whose acceptsImages is false when images are attached", () => {
    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "deepseek-r1",
        models: [model({ acceptsImages: false })],
      }),
    ).toBe("DeepSeek R1 can't see pictures");
  });

  it("falls back to 'This model' when a non-vision model has no display name", () => {
    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "unnamed",
        models: [model({ slug: "unnamed", name: "   ", acceptsImages: false })],
      }),
    ).toBe("This model can't see pictures");
  });

  it("strips a duplicate subProvider prefix from the model name", () => {
    expect(
      pictureNoteText({
        hasImages: true,
        provider: OPENCODE,
        model: "deepseek/deepseek-reasoner",
        models: [
          model({
            slug: "deepseek/deepseek-reasoner",
            name: "DeepSeek: DeepSeek Reasoner",
            subProvider: "DeepSeek",
            acceptsImages: false,
          }),
        ],
      }),
    ).toBe("DeepSeek Reasoner can't see pictures");
  });

  it("returns null for models that accept images or leave acceptsImages unknown", () => {
    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "vision",
        models: [model({ slug: "vision", name: "Vision", acceptsImages: true })],
      }),
    ).toBeNull();

    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "legacy",
        models: [model({ slug: "legacy", name: "Legacy" })],
      }),
    ).toBeNull();

    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "unlisted",
        models: [model({ slug: "deepseek-r1", acceptsImages: false })],
      }),
    ).toBeNull();
  });

  it("returns null when there are no image attachments or only text files", () => {
    expect(
      pictureNoteText({
        images: [],
        preparingImages: [],
        queuedAttachments: [{ attachment: { type: "file" } }],
        provider: CODEX,
        model: "deepseek-r1",
        models: [model({ acceptsImages: false })],
      }),
    ).toBeNull();

    expect(
      hasPictureAttachments({
        images: [],
        preparingImages: [],
        queuedAttachments: [{ attachment: { type: "file" } }],
      }),
    ).toBe(false);

    expect(
      hasPictureAttachments({
        images: [],
        preparingImages: [{ id: "prep-1" }],
      }),
    ).toBe(true);

    expect(
      hasPictureAttachments({
        queuedAttachments: [{ attachment: { type: "image" } }],
      }),
    ).toBe(true);
  });

  it("matches aliased default models and specialized nabla-* agent catalogs", () => {
    expect(
      pictureNoteText({
        hasImages: true,
        provider: ANTIGRAVITY,
        model: ANTIGRAVITY_DEFAULT_MODEL,
        models: [
          model({
            slug: "gemini-text",
            name: "Gemini Text",
            isDefault: true,
            aliases: [ANTIGRAVITY_DEFAULT_MODEL],
            acceptsImages: false,
          }),
        ],
      }),
    ).toBe("Gemini Text can't see pictures");

    const delId = NablaInstanceId.make("nabla-del");
    const delProvider = provider(delId, CODEX, [
      model({ slug: "openrouter-luna", name: "Luna (OpenRouter)", acceptsImages: false }),
    ]);
    expect(
      pictureNoteText({
        hasImages: true,
        provider: delProvider.driver,
        model: "openrouter-luna",
        models: delProvider.models,
      }),
    ).toBe("Luna (OpenRouter) can't see pictures");
  });

  it("checks each selected model in multi-model drafts", () => {
    const codexId = ProviderInstanceId.make("codex");
    const opencodeId = ProviderInstanceId.make("opencode");
    const providers = [
      provider(codexId, CODEX, [
        model({ slug: "gpt-vision", name: "GPT Vision", acceptsImages: true }),
        model({ slug: "gpt-text", name: "GPT Text", acceptsImages: false }),
      ]),
      provider(opencodeId, OPENCODE, [
        model({ slug: "deepseek-r1", name: "DeepSeek R1", acceptsImages: false }),
      ]),
    ];

    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "gpt-text",
        models: providers[0]!.models,
        multipleModelSelections: [{ instanceId: codexId, model: "gpt-vision" }],
        providerStatuses: providers,
      }),
    ).toBeNull();

    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "gpt-vision",
        models: providers[0]!.models,
        multipleModelSelections: [
          { instanceId: codexId, model: "gpt-vision" },
          { instanceId: opencodeId, model: "deepseek-r1" },
        ],
        providerStatuses: providers,
      }),
    ).toBe("DeepSeek R1 can't see pictures");

    expect(
      pictureNoteText({
        hasImages: true,
        provider: CODEX,
        model: "gpt-vision",
        models: providers[0]!.models,
        multipleModelSelections: [
          { instanceId: codexId, model: "gpt-text" },
          { instanceId: opencodeId, model: "deepseek-r1" },
        ],
        providerStatuses: providers,
      }),
    ).toBe("GPT Text, DeepSeek R1 can't see pictures");
  });
});
