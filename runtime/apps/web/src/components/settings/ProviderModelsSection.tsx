import {
  ArrowDownIcon,
  ArrowUpIcon,
  CircleAlertIcon,
  PencilIcon,
  PlusIcon,
  StarIcon,
  XIcon,
} from "lucide-react";
import { useGT } from "../../nabla/lazyGt";
import { memo, useEffect, useRef, useState } from "react";
import {
  ProviderDriverKind,
  type ProviderInstanceId,
  type ServerProviderModel,
  type ServerProviderReconnectNeededModel,
} from "@nabla-engine/contracts";
import { isReasoningControl } from "@nabla-engine/client-runtime/model-traits";
import {
  type CustomModelDefinition,
  DEFAULT_LABS_MODEL_DISPLAY_NAME,
  currentModelSlug,
  isRawErrorLikeModelText,
  isRawLabsOrLegacyKey,
  modelPreferenceKeys,
  normalizeCustomModelSlug,
  sanitizeLabsDisplayName,
  sanitizeLabsFailingEntryName,
  sanitizeLocalModelDisplayName,
} from "@nabla-engine/shared/model";

import { useStableCallback } from "../../hooks/useStableCallback";
import { cn } from "../../lib/utils";
import {
  modelMatchesPreferenceSet,
  sortModelsForProviderInstance,
  staleFavoriteKeys,
} from "../../modelOrdering";
import { MAX_CUSTOM_MODEL_LENGTH } from "../../modelSelection";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Switch } from "../ui/switch";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../ui/tooltip";
import { CustomModelEditor } from "./CustomModelEditor";

const CUSTOM_MODEL_PLACEHOLDER_BY_KIND: Partial<Record<ProviderDriverKind, string>> = {
  [ProviderDriverKind.make("codex")]: "gpt-6.7-codex-ultra-preview",
  [ProviderDriverKind.make("claudeAgent")]: "claude-sonnet-5",
  [ProviderDriverKind.make("cursor")]: "claude-sonnet-4-6",
  [ProviderDriverKind.make("opencode")]: "openai/gpt-5",
  [ProviderDriverKind.make("pi")]: "anthropic/claude-sonnet-5",
};

const FILTER_THRESHOLD = 8;

const PROVIDER_ALIAS_SLUGS = new Set(["default", "auto"]);

function hasReasoningControl(model: ServerProviderModel): boolean {
  return (model.capabilities?.optionDescriptors ?? []).some(isReasoningControl);
}

// Reasoning is the norm, so only its absence is labeled, and only when other models have it.
// Custom and null capabilities are fallbacks or user-written, not discovered, so they prove nothing.
// Alias slugs ("default", Cursor's "auto") defer to the provider's own model choice, so reasoning is unknown.
function describeModelCapabilities(
  model: ServerProviderModel,
  flagMissingReasoning: boolean,
): string[] {
  const descriptors = model.capabilities?.optionDescriptors ?? [];
  const labels: string[] = [];
  const hasFastMode = descriptors.some(
    (descriptor) =>
      descriptor.id === "fastMode" ||
      (descriptor.id === "serviceTier" &&
        descriptor.type === "select" &&
        descriptor.options.some((option) => option.id === "fast" || option.label === "Fast")),
  );
  if (hasFastMode) labels.push("Fast mode");
  if (
    flagMissingReasoning &&
    !model.isCustom &&
    model.capabilities &&
    !PROVIDER_ALIAS_SLUGS.has(model.slug) &&
    !hasReasoningControl(model)
  ) {
    labels.push("No reasoning");
  }
  return labels;
}

export function groupModelsForDisplay<
  T extends {
    readonly slug: string;
    readonly aliases?: ReadonlyArray<string> | undefined;
    readonly isCustom: boolean;
  },
>(
  models: ReadonlyArray<T>,
  options: {
    readonly favoriteModels: ReadonlySet<string>;
    readonly hiddenModels: ReadonlySet<string>;
    readonly modelOrder: ReadonlyArray<string>;
  },
): T[] {
  const ordered = sortModelsForProviderInstance(models, {
    favoriteModels: options.favoriteModels,
    groupFavorites: true,
    modelOrder: options.modelOrder,
  });
  const isHidden = (model: T) =>
    !model.isCustom && modelMatchesPreferenceSet(model, options.hiddenModels);
  return [
    ...ordered.filter((model) => options.favoriteModels.has(model.slug)),
    ...ordered.filter((model) => !options.favoriteModels.has(model.slug) && !isHidden(model)),
    ...ordered.filter((model) => !options.favoriteModels.has(model.slug) && isHidden(model)),
  ];
}

export function toggleProviderModelHidden(
  models: ReadonlyArray<Pick<ServerProviderModel, "slug" | "aliases" | "isCustom">>,
  hiddenModels: ReadonlyArray<string>,
  slug: string,
  hidden: boolean,
): { readonly next: string[]; readonly affectedModels: string[] } | null {
  const target = models.find((model) => model.slug === slug);
  const keys = new Set(target ? modelPreferenceKeys(target) : [slug]);
  const matchedHidden = hiddenModels.filter((entry) => keys.has(entry));
  const currentlyHidden = matchedHidden.length > 0;
  if (hidden === currentlyHidden) return null;
  const cleaned = hiddenModels.filter((entry) => !keys.has(entry));
  return {
    next: hidden ? [...cleaned, slug] : cleaned,
    affectedModels: [...new Set([slug, ...matchedHidden])],
  };
}

export function nextHiddenModelsForBulkToggle(
  models: ReadonlyArray<Pick<ServerProviderModel, "slug" | "aliases" | "isCustom">>,
  hiddenModels: ReadonlyArray<string>,
): { readonly next: string[]; readonly affectedModels: string[] } {
  const builtInModels = models.filter((model) => !model.isCustom);
  const builtInSlugs = builtInModels.map((model) => model.slug);
  const builtInKeys = new Set(builtInModels.flatMap((model) => modelPreferenceKeys(model)));
  const hiddenSet = new Set(hiddenModels);
  const allBuiltInModelsHidden = builtInModels.every((model) =>
    modelMatchesPreferenceSet(model, hiddenSet),
  );
  const staleHiddenKeys = hiddenModels.filter((entry) => builtInKeys.has(entry));
  const cleaned = hiddenModels.filter((entry) => !builtInKeys.has(entry));
  const affectedModels = [...new Set([...builtInSlugs, ...staleHiddenKeys])];

  if (allBuiltInModelsHidden) {
    return { next: cleaned, affectedModels };
  }

  return {
    next: [...new Set([...cleaned, ...builtInSlugs])],
    affectedModels,
  };
}

interface ProviderModelsSectionProps {
  readonly instanceId: ProviderInstanceId;
  readonly driverKind: ProviderDriverKind | null;
  readonly models: ReadonlyArray<ServerProviderModel>;
  readonly customModels: ReadonlyArray<CustomModelDefinition>;
  readonly canManageCustomModels: boolean;
  readonly canWritePreferences?: boolean;
  readonly hiddenModels: ReadonlyArray<string>;
  readonly favoriteModels: ReadonlyArray<string>;
  readonly modelOrder: ReadonlyArray<string>;
  /** Resolves true once the custom models are saved. */
  readonly onChange: (next: ReadonlyArray<CustomModelDefinition>) => Promise<boolean>;
  readonly onHiddenModelsChange: (
    next: ReadonlyArray<string>,
    affectedModels: ReadonlyArray<string>,
  ) => void;
  readonly onFavoriteModelsChange: (next: ReadonlyArray<string>) => void;
  readonly onToggleFavorite: (model: string, savedAs: ReadonlyArray<string>) => void;
  readonly onModelOrderChange: (next: ReadonlyArray<string>) => void;
  /** Labs entries failing descriptor/URL/revision validation, retained until republished. */
  readonly reconnectNeededModels?: ReadonlyArray<ServerProviderReconnectNeededModel> | undefined;
  /** Reconnects a failing Labs entry via provider refresh and loopback publish navigation. */
  readonly onReconnectLabs?:
    | ((entry: ServerProviderReconnectNeededModel) => void | Promise<void>)
    | undefined;
  readonly isReconnectingLabs?: boolean | undefined;
}

export function ProviderModelsSection({
  instanceId,
  driverKind,
  models,
  customModels,
  canManageCustomModels,
  canWritePreferences = true,
  hiddenModels,
  favoriteModels,
  modelOrder,
  onChange,
  onHiddenModelsChange,
  onFavoriteModelsChange,
  onToggleFavorite,
  onModelOrderChange,
  reconnectNeededModels = [],
  onReconnectLabs,
  isReconnectingLabs = false,
}: ProviderModelsSectionProps) {
  const gt = useGT();
  const [input, setInput] = useState("");
  const [isAdding, setIsAdding] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const addAttemptRef = useRef(0);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [editingSlug, setEditingSlug] = useState<string | null>(null);
  const editAttemptRef = useRef(0);
  const listRef = useRef<HTMLDivElement>(null);
  const scrollToSlugRef = useRef<string | null>(null);
  const labsFallbackLabel = gt("Nabla Labs model");
  // A saved entry the server holds under a reconnect row shows there instead, never deleted.
  const savedForReconnect = new Set(
    reconnectNeededModels.flatMap((entry) => entry.savedSlugs ?? []),
  );
  const activeModels = models.filter(
    (model) => !(model.isCustom && savedForReconnect.has(model.slug)),
  );
  const formatFailingLabsLabel = (raw: string | null | undefined): string => {
    const trimmed = raw?.trim();
    if (!trimmed || trimmed === DEFAULT_LABS_MODEL_DISPLAY_NAME) {
      return labsFallbackLabel;
    }
    return sanitizeLabsFailingEntryName(trimmed, labsFallbackLabel);
  };
  const reconnectEntries: ReadonlyArray<ServerProviderReconnectNeededModel> =
    reconnectNeededModels.map((entry) => ({
      id: entry.id,
      name: formatFailingLabsLabel(entry.name),
      ...(entry.savedSlugs ? { savedSlugs: entry.savedSlugs } : {}),
      ...(entry.reconnectUrl ? { reconnectUrl: entry.reconnectUrl } : {}),
    }));

  const hiddenModelSet = new Set(hiddenModels);
  const favoriteModelSet = new Set(
    favoriteModels.map((saved) => currentModelSlug(activeModels, saved)),
  );
  const reportedSlugs = new Set(activeModels.map((model) => model.slug));
  // A favorite the provider no longer reports (disabled, signed out, model removed)
  // still needs a row, or its star could never be cleared.
  const unreportedFavoriteModels = [...favoriteModelSet].flatMap((slug): ServerProviderModel[] =>
    reportedSlugs.has(slug) || savedForReconnect.has(slug)
      ? []
      : [
          {
            slug,
            name: isRawLabsOrLegacyKey(slug)
              ? sanitizeLabsDisplayName(slug, labsFallbackLabel)
              : slug,
            isCustom: false,
            capabilities: null,
          },
        ],
  );
  const displayModels = groupModelsForDisplay([...activeModels, ...unreportedFavoriteModels], {
    favoriteModels: favoriteModelSet,
    hiddenModels: hiddenModelSet,
    modelOrder,
  });
  const favoriteCount = displayModels.filter((model) => favoriteModelSet.has(model.slug)).length;
  const hiddenCount = displayModels.filter(
    (model) => !model.isCustom && modelMatchesPreferenceSet(model, hiddenModelSet),
  ).length;
  const flagMissingReasoning = activeModels.some(hasReasoningControl);
  const showFilter = activeModels.length > FILTER_THRESHOLD;
  const normalizedFilter = filter.trim().toLowerCase();
  const isFiltering = showFilter && normalizedFilter.length > 0;
  const visibleModels = isFiltering
    ? displayModels.filter(
        (model) =>
          model.name.toLowerCase().includes(normalizedFilter) ||
          (!isRawLabsOrLegacyKey(model.slug) &&
            model.slug.toLowerCase().includes(normalizedFilter)),
      )
    : displayModels;
  const visibleReconnectEntries = isFiltering
    ? reconnectEntries.filter((entry) => entry.name.toLowerCase().includes(normalizedFilter))
    : reconnectEntries;

  // A model added or moved lands in a later commit, so each commit looks for the pending row.
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- scrolls the pending model's DOM row into view once a later commit renders it
  useEffect(() => {
    const slug = scrollToSlugRef.current;
    if (slug === null) return;
    const row = listRef.current?.querySelector<HTMLElement>(
      `[data-model-slug="${CSS.escape(slug)}"]`,
    );
    if (!row) return;
    scrollToSlugRef.current = null;
    row.scrollIntoView({ block: "nearest" });
  });

  // Derive after the effect and use hiddenModels directly to preserve the editor's option-array cache.
  const builtInModels = models.filter((model) => !model.isCustom);
  const allBuiltInModelsHidden =
    builtInModels.length > 0 &&
    builtInModels.every((model) => modelMatchesPreferenceSet(model, hiddenModelSet));

  const handleAdd = async () => {
    if (!canManageCustomModels || driverKind === "antigravity" || isSaving) return;
    const normalized = normalizeCustomModelSlug(input);
    if (!normalized) {
      setError("Enter a model slug.");
      return;
    }
    if (models.some((model) => !model.isCustom && model.slug === normalized)) {
      setError("That model is already built in.");
      return;
    }
    if (normalized.length > MAX_CUSTOM_MODEL_LENGTH) {
      setError(`Model slugs must be ${MAX_CUSTOM_MODEL_LENGTH} characters or less.`);
      return;
    }
    if (customModels.some((entry) => entry.slug === normalized)) {
      setError("That custom model is already saved.");
      return;
    }

    addAttemptRef.current += 1;
    const attempt = addAttemptRef.current;
    setIsSaving(true);
    const saved = await onChange([
      ...customModels,
      { slug: normalized, name: normalized, capabilities: null },
    ]);
    setIsSaving(false);
    // Cancel bumps the attempt, so a late save cannot close the draft opened after it.
    if (!saved || attempt !== addAttemptRef.current) return;
    scrollToSlugRef.current = normalized;
    setFilter("");
    setInput("");
    setError(null);
    setIsAdding(false);
  };

  const cancelAdd = () => {
    addAttemptRef.current += 1;
    setInput("");
    setError(null);
    setIsAdding(false);
  };

  const handleRemove = (...slugs: ReadonlyArray<string>) => {
    if (!canManageCustomModels) return;
    if (editingSlug !== null && slugs.includes(editingSlug)) {
      editAttemptRef.current += 1;
      setEditingSlug(null);
    }
    void onChange(customModels.filter((entry) => !slugs.includes(entry.slug)));
    onModelOrderChange(modelOrder.filter((model) => !slugs.includes(model)));
    onFavoriteModelsChange(favoriteModels.filter((model) => !slugs.includes(model)));
    setError(null);
  };

  const handleSaveEdit = async (next: CustomModelDefinition) => {
    if (!canManageCustomModels) return;
    const attempt = ++editAttemptRef.current;
    const saved = await onChange(
      customModels.map((entry) => (entry.slug === next.slug ? next : entry)),
    );
    if (saved && attempt === editAttemptRef.current) setEditingSlug(null);
  };

  const setHidden = (slug: string, hidden: boolean) => {
    if (!canWritePreferences) return;
    const change = toggleProviderModelHidden(models, hiddenModels, slug, hidden);
    if (!change) return;
    onHiddenModelsChange(change.next, change.affectedModels);
  };

  const handleToggleFavorite = (slug: string) => {
    if (!canWritePreferences) return;
    onToggleFavorite(slug, staleFavoriteKeys(models, favoriteModels, slug));
  };

  const groupOf = (model: (typeof displayModels)[number]) =>
    favoriteModelSet.has(model.slug)
      ? "favorite"
      : !model.isCustom && modelMatchesPreferenceSet(model, hiddenModelSet)
        ? "hidden"
        : "visible";
  const handleMove = (slug: string, direction: -1 | 1) => {
    if (!canWritePreferences) return;
    const index = displayModels.findIndex((model) => model.slug === slug);
    const nextIndex = index + direction;
    if (index < 0 || nextIndex < 0 || nextIndex >= displayModels.length) return;
    if (groupOf(displayModels[index]!) !== groupOf(displayModels[nextIndex]!)) return;
    const next = displayModels.map((model) => model.slug);
    [next[index], next[nextIndex]] = [next[nextIndex]!, next[index]!];
    onModelOrderChange(next);
  };

  const handleToggleEdit = useStableCallback((slug: string) => {
    if (!canManageCustomModels) return;
    editAttemptRef.current += 1;
    setEditingSlug((current) => (current === slug ? null : slug));
  });
  const rowHandlers = {
    onToggleFavorite: useStableCallback(handleToggleFavorite),
    onMove: useStableCallback(handleMove),
    onSetHidden: useStableCallback(setHidden),
    onToggleEdit: handleToggleEdit,
    onRemove: useStableCallback(handleRemove),
  };

  const renderRow = (model: (typeof displayModels)[number]) => {
    const group = groupOf(model);
    const index = displayModels.indexOf(model);
    const previousModel = displayModels[index - 1];
    const nextModel = displayModels[index + 1];
    return (
      <ProviderModelRow
        key={`${instanceId}:${model.slug}`}
        driverKind={driverKind}
        model={model}
        isHidden={!model.isCustom && modelMatchesPreferenceSet(model, hiddenModelSet)}
        isFavorite={group === "favorite"}
        canMoveUp={!isFiltering && previousModel !== undefined && groupOf(previousModel) === group}
        canMoveDown={!isFiltering && nextModel !== undefined && groupOf(nextModel) === group}
        isFiltering={isFiltering}
        flagMissingReasoning={flagMissingReasoning}
        canWritePreferences={canWritePreferences}
        canManageCustomModels={canManageCustomModels}
        {...rowHandlers}
      />
    );
  };

  const groupLabel = (label: string, isFirst: boolean) => (
    <div className={cn("px-2 pb-1.5 text-2xs text-muted-foreground", isFirst ? "pt-1" : "pt-5")}>
      {label}
    </div>
  );

  return (
    <div className="lg:flex lg:h-full lg:min-h-0 lg:flex-col">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {showFilter ? (
          <Input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder="Filter models"
            size="sm"
            className="w-56 max-w-full"
            spellCheck={false}
            aria-label="Filter models"
          />
        ) : null}
        <div className="flex items-center gap-2">
          {builtInModels.length > 0 ? (
            <Button
              type="button"
              size="xs"
              variant="ghost-muted"
              onClick={() => {
                const change = nextHiddenModelsForBulkToggle(models, hiddenModels);
                onHiddenModelsChange(change.next, change.affectedModels);
              }}
            >
              {allBuiltInModelsHidden ? "Enable all" : "Disable all"}
            </Button>
          ) : null}
          <span className="text-xs text-muted-foreground">
            {models.length} model{models.length === 1 ? "" : "s"}
            {favoriteCount > 0
              ? ` · ${favoriteCount} favorite${favoriteCount === 1 ? "" : "s"}`
              : ""}
            {hiddenCount > 0 ? ` · ${hiddenCount} hidden` : ""}
          </span>
        </div>
        {driverKind !== "antigravity" && !isAdding ? (
          <Button
            type="button"
            size="xs"
            variant="ghost-muted"
            // The ghost padding would inset the label from the column edge the toggles align to.
            className="-me-2 ml-auto"
            onClick={() => setIsAdding(true)}
          >
            <PlusIcon className="size-3" />
            Add custom model
          </Button>
        ) : null}
      </div>
      <div
        ref={listRef}
        className="mt-2 -mx-2 max-h-64 overflow-y-auto lg:max-h-none lg:min-h-0 lg:flex-1"
      >
        {visibleModels.length === 0 && visibleReconnectEntries.length === 0 ? (
          <p className="px-2 py-2 text-xs text-muted-foreground">
            {isFiltering ? "No models match." : "No models reported for this provider yet."}
          </p>
        ) : null}
        {visibleModels.map((model, index) => {
          const group = groupOf(model);
          const previous = visibleModels[index - 1];
          const startsGroup = previous === undefined || groupOf(previous) !== group;
          const editingEntry =
            canManageCustomModels && model.isCustom && editingSlug === model.slug
              ? customModels.find((entry) => entry.slug === model.slug)
              : undefined;
          return (
            <div key={`${instanceId}:${model.slug}:group`}>
              {startsGroup && favoriteCount > 0 && group === "favorite"
                ? groupLabel("Favorites", index === 0)
                : null}
              {startsGroup && favoriteCount > 0 && group === "visible"
                ? groupLabel("All", index === 0)
                : null}
              {startsGroup && group === "hidden"
                ? groupLabel("Hidden from picker", index === 0)
                : null}
              {renderRow(model)}
              {editingEntry ? (
                <CustomModelEditor
                  key={`${instanceId}:${model.slug}:editor`}
                  instanceId={instanceId}
                  driverKind={driverKind}
                  entry={editingEntry}
                  builtInModels={builtInModels}
                  onSave={(next) => void handleSaveEdit(next)}
                  onDraftChange={() => {
                    editAttemptRef.current += 1;
                  }}
                  onCancel={() => {
                    editAttemptRef.current += 1;
                    setEditingSlug(null);
                  }}
                />
              ) : null}
            </div>
          );
        })}
        {visibleReconnectEntries.length > 0 ? (
          <div data-labs-reconnect-section="true" className="mt-1">
            {visibleModels.length > 0 ? groupLabel(gt("Reconnect needed"), false) : null}
            {visibleReconnectEntries.map((entry) => (
              <div
                key={`${instanceId}:reconnect:${entry.id}`}
                data-labs-reconnect-entry="true"
                className="flex min-h-7 items-center justify-between gap-2 rounded-md px-2 py-1"
              >
                <span className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
                  <CircleAlertIcon className="size-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate text-foreground/90">{entry.name}</span>
                </span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <Badge variant="secondary" size="sm">
                    {gt("Reconnect needed")}
                  </Badge>
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    disabled={isReconnectingLabs || onReconnectLabs === undefined}
                    onClick={() => void onReconnectLabs?.(entry)}
                  >
                    {isReconnectingLabs ? gt("Reconnecting...") : gt("Reconnect")}
                  </Button>
                  {entry.savedSlugs && entry.savedSlugs.length > 0 ? (
                    <Tooltip>
                      <TooltipTrigger
                        render={
                          <Button
                            size="icon-micro"
                            variant="ghost-muted"
                            disabled={!canManageCustomModels}
                            aria-label={`Remove ${entry.name}`}
                            onClick={() => handleRemove(...(entry.savedSlugs ?? []))}
                          />
                        }
                      >
                        <XIcon className="size-3" />
                      </TooltipTrigger>
                      <TooltipPopup side="top">Remove custom model</TooltipPopup>
                    </Tooltip>
                  ) : null}
                </span>
              </div>
            ))}
          </div>
        ) : null}
      </div>

      {driverKind === "antigravity" || !canManageCustomModels ? null : isAdding ? (
        <div className="mt-3 flex flex-col gap-2 sm:flex-row">
          <Input
            id={`provider-instance-${instanceId}-custom-model`}
            size="sm"
            autoFocus
            readOnly={isSaving}
            value={input}
            onChange={(event) => {
              setInput(event.target.value);
              if (error) setError(null);
            }}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                event.preventDefault();
                cancelAdd();
                return;
              }
              if (event.key !== "Enter") return;
              event.preventDefault();
              void handleAdd();
            }}
            placeholder={driverKind ? CUSTOM_MODEL_PLACEHOLDER_BY_KIND[driverKind] : "model-slug"}
            spellCheck={false}
          />
          <div className="flex shrink-0 gap-2">
            <Button size="sm" variant="outline" disabled={isSaving} onClick={handleAdd}>
              Add
            </Button>
            <Button size="sm" variant="ghost" onClick={cancelAdd}>
              Cancel
            </Button>
          </div>
        </div>
      ) : null}

      {driverKind !== "antigravity" && error ? (
        <p className="mt-2 text-xs text-destructive">{error}</p>
      ) : null}
    </div>
  );
}

const ProviderModelRow = memo(function ProviderModelRow({
  driverKind,
  model,
  isHidden,
  isFavorite,
  canMoveUp,
  canMoveDown,
  isFiltering,
  flagMissingReasoning,
  canWritePreferences,
  canManageCustomModels,
  onToggleFavorite,
  onMove,
  onSetHidden,
  onToggleEdit,
  onRemove,
}: {
  readonly driverKind: ProviderDriverKind | null | undefined;
  readonly model: ServerProviderModel;
  readonly isHidden: boolean;
  readonly isFavorite: boolean;
  readonly canMoveUp: boolean;
  readonly canMoveDown: boolean;
  readonly isFiltering: boolean;
  readonly flagMissingReasoning: boolean;
  readonly canWritePreferences: boolean;
  readonly canManageCustomModels: boolean;
  readonly onToggleFavorite: (slug: string) => void;
  readonly onMove: (slug: string, direction: -1 | 1) => void;
  readonly onSetHidden: (slug: string, hidden: boolean) => void;
  readonly onToggleEdit: (slug: string) => void;
  readonly onRemove: (slug: string) => void;
}) {
  const gt = useGT();
  const isLocalModelDriver = driverKind === "localModel";
  const hasRawLabsKey = isRawLabsOrLegacyKey(model.name) || isRawLabsOrLegacyKey(model.slug);
  const safeName = isLocalModelDriver
    ? sanitizeLocalModelDisplayName(
        model.name,
        hasRawLabsKey ? gt("Nabla Labs model") : gt("Local model"),
      )
    : isRawLabsOrLegacyKey(model.name)
      ? sanitizeLabsDisplayName(model.name, gt("Nabla Labs model"))
      : model.name;
  const hideSlug =
    isRawLabsOrLegacyKey(model.slug) || (isLocalModelDriver && isRawErrorLikeModelText(model.slug));
  const capLabels = describeModelCapabilities(model, flagMissingReasoning);
  const nameClassName = cn("text-xs", isHidden ? "text-muted-foreground" : "text-foreground/90");
  const pickerTooltip = model.isCustom
    ? "Custom models are always shown in the picker"
    : isHidden
      ? "Hidden from picker"
      : "Shown in picker";

  return (
    <div
      data-model-slug={model.slug}
      className={cn(
        "grid h-7 grid-cols-[1.5rem_minmax(0,1fr)_auto_minmax(5.5rem,auto)_auto] items-center gap-2 rounded-md px-2 transition-colors hover:bg-muted/30",
        isHidden && "opacity-50",
      )}
    >
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              size="icon-micro"
              variant="ghost-muted"
              disabled={!canWritePreferences}
              onClick={() => onToggleFavorite(model.slug)}
              aria-label={`${isFavorite ? "Remove" : "Add"} ${safeName} ${
                isFavorite ? "from" : "to"
              } favorites`}
            />
          }
        >
          <StarIcon className={cn("size-3", isFavorite && "fill-current text-warning")} />
        </TooltipTrigger>
        <TooltipPopup side="top">
          {isFavorite ? "Remove from favorites" : "Add to favorites"}
        </TooltipPopup>
      </Tooltip>
      <span className="flex min-w-0 items-baseline gap-2">
        <Tooltip>
          <TooltipTrigger
            render={
              <span tabIndex={0} className="flex min-w-0 items-baseline gap-2 overflow-hidden" />
            }
          >
            <span className={cn(nameClassName, "max-w-full shrink-0 truncate")}>{safeName}</span>
            {safeName !== model.slug && !hideSlug ? (
              <code className="truncate font-mono text-2xs text-muted-foreground/70">
                {model.slug}
              </code>
            ) : null}
          </TooltipTrigger>
          <TooltipPopup side="top" align="start">
            <div>{safeName}</div>
            {safeName !== model.slug && !hideSlug ? (
              <code className="font-mono text-2xs text-muted-foreground">{model.slug}</code>
            ) : null}
          </TooltipPopup>
        </Tooltip>
        {model.isCustom ? (
          <span className="shrink-0 text-2xs text-muted-foreground/70">custom</span>
        ) : null}
      </span>
      <span className="text-2xs text-muted-foreground/70">
        {capLabels.length > 0 ? (
          <span className="hidden sm:inline">{capLabels.join(" · ")}</span>
        ) : null}
      </span>
      <span className="flex shrink-0 items-center justify-end gap-0.5">
        {!isHidden && !isFiltering ? (
          <>
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    size="icon-micro"
                    variant="ghost-muted"
                    disabled={!canWritePreferences || !canMoveUp}
                    onClick={() => onMove(model.slug, -1)}
                    aria-label={`Move ${safeName} up`}
                  />
                }
              >
                <ArrowUpIcon className="size-3" />
              </TooltipTrigger>
              <TooltipPopup side="top">Move up</TooltipPopup>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    size="icon-micro"
                    variant="ghost-muted"
                    disabled={!canWritePreferences || !canMoveDown}
                    onClick={() => onMove(model.slug, 1)}
                    aria-label={`Move ${safeName} down`}
                  />
                }
              >
                <ArrowDownIcon className="size-3" />
              </TooltipTrigger>
              <TooltipPopup side="top">Move down</TooltipPopup>
            </Tooltip>
          </>
        ) : null}
        {model.isCustom ? (
          <>
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    size="icon-micro"
                    variant="ghost-muted"
                    disabled={!canManageCustomModels}
                    aria-label={`Edit ${hideSlug ? safeName : model.slug}`}
                    onClick={() => onToggleEdit(model.slug)}
                  />
                }
              >
                <PencilIcon className="size-3" />
              </TooltipTrigger>
              <TooltipPopup side="top">Edit name and options</TooltipPopup>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    size="icon-micro"
                    variant="ghost-muted"
                    disabled={!canManageCustomModels}
                    aria-label={`Remove ${hideSlug ? safeName : model.slug}`}
                    onClick={() => onRemove(model.slug)}
                  />
                }
              >
                <XIcon className="size-3" />
              </TooltipTrigger>
              <TooltipPopup side="top">Remove custom model</TooltipPopup>
            </Tooltip>
          </>
        ) : null}
      </span>
      {/* Disabled switches receive no pointer events; wrap the tooltip trigger. */}
      <Tooltip>
        <TooltipTrigger render={<span className="flex shrink-0 items-center" />}>
          <Switch
            size="sm"
            checked={!isHidden}
            disabled={!canWritePreferences || model.isCustom}
            onCheckedChange={(checked) => onSetHidden(model.slug, !checked)}
            aria-label={`Show ${safeName} in the model picker`}
          />
        </TooltipTrigger>
        <TooltipPopup side="top">{pickerTooltip}</TooltipPopup>
      </Tooltip>
    </div>
  );
});
