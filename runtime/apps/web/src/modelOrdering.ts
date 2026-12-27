import type { ProviderInstanceId } from "@nabla-engine/contracts";
import { currentModelSlug, modelPreferenceKeys } from "@nabla-engine/shared/model";
import * as Arr from "effect/Array";
import * as Order from "effect/Order";

const LABS_ENDPOINT_ID_OR_REF_RE = /^ep_[0-9a-f]{16}(?:@r[1-9][0-9]{0,8})?$/i;

/** Whether a model slug uses a Nabla Labs selection key format (`labs:`, `@labs`, or endpoint ref). */
export function isLabsSelectionKey(value: string | null | undefined): boolean {
  const trimmed = value?.trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  return (
    lower.startsWith("labs:") || lower.endsWith("@labs") || LABS_ENDPOINT_ID_OR_REF_RE.test(trimmed)
  );
}

export interface ModelSlugItem {
  readonly slug: string;
  readonly aliases?: ReadonlyArray<string> | undefined;
}

export interface ProviderModelItem extends ModelSlugItem {
  readonly instanceId: ProviderInstanceId;
}

export function modelMatchesPreferenceSet(
  model: ModelSlugItem,
  preferences: ReadonlySet<string>,
): boolean {
  return modelPreferenceKeys(model).some((key) => preferences.has(key));
}

/** The older keys `slug` is still starred under, which un-starring it must also clear. */
export function staleFavoriteKeys(
  models: ReadonlyArray<ModelSlugItem>,
  favoriteModels: ReadonlyArray<string>,
  slug: string,
): string[] {
  return favoriteModels.filter(
    (saved) => saved !== slug && currentModelSlug(models, saved) === slug,
  );
}

function rankModelInOrder(
  model: ModelSlugItem,
  orderBySlug: ReadonlyMap<string, number>,
): number | undefined {
  let best: number | undefined;
  for (const key of modelPreferenceKeys(model)) {
    const rank = orderBySlug.get(key);
    if (rank !== undefined && (best === undefined || rank < best)) {
      best = rank;
    }
  }
  return best;
}

export function providerModelKey(instanceId: ProviderInstanceId, slug: string): string {
  return `${instanceId}:${slug}`;
}

function rankByValue(values: ReadonlyArray<string>): ReadonlyMap<string, number> {
  return new Map(Arr.map(values, (value, index) => [value, index] as const));
}

function toSet(
  values: ReadonlySet<string> | ReadonlyArray<string> | undefined,
): ReadonlySet<string> {
  return values instanceof Set ? values : new Set(values ?? []);
}

function byOptionalRank<T>(rank: (item: T) => number | undefined): Order.Order<T> {
  return Order.mapInput(Order.Number, (item: T) => rank(item) ?? Number.POSITIVE_INFINITY);
}

function byTrueFirst<T>(predicate: (item: T) => boolean): Order.Order<T> {
  return Order.mapInput(Order.flip(Order.Boolean), predicate);
}

export function sortModelsForProviderInstance<T extends ModelSlugItem>(
  models: ReadonlyArray<T>,
  options?: {
    readonly modelOrder?: ReadonlyArray<string>;
    readonly favoriteModels?: ReadonlySet<string> | ReadonlyArray<string>;
    readonly groupFavorites?: boolean;
  },
): T[] {
  const modelOrder = options?.modelOrder ?? [];
  const favoriteModels = toSet(options?.favoriteModels);
  const orderBySlug = rankByValue(modelOrder);
  const originalOrder = rankByValue(Arr.map(models, (model) => model.slug));
  const orders: Array<Order.Order<T>> = [
    ...(options?.groupFavorites === true
      ? [byTrueFirst<T>((model) => favoriteModels.has(model.slug))]
      : []),
    byOptionalRank((model) => rankModelInOrder(model, orderBySlug)),
    byOptionalRank((model) => originalOrder.get(model.slug)),
  ];

  return Arr.sort(models, Order.combineAll(orders));
}

export function sortProviderModelItems<T extends ProviderModelItem>(
  items: ReadonlyArray<T>,
  options?: {
    readonly favoriteModelKeys?: ReadonlySet<string> | ReadonlyArray<string>;
    readonly groupFavorites?: boolean;
    readonly instanceOrder?: ReadonlyArray<ProviderInstanceId>;
  },
): T[] {
  const favoriteModelKeys = toSet(options?.favoriteModelKeys);
  const instanceOrder = new Map(
    Arr.map(options?.instanceOrder ?? [], (instanceId, index) => [instanceId, index] as const),
  );
  const originalOrder = rankByValue(
    Arr.map(items, (item) => providerModelKey(item.instanceId, item.slug)),
  );
  const orders: Array<Order.Order<T>> = [
    ...(options?.groupFavorites === true
      ? [
          byTrueFirst<T>((item) =>
            favoriteModelKeys.has(providerModelKey(item.instanceId, item.slug)),
          ),
        ]
      : []),
    byOptionalRank((item) => instanceOrder.get(item.instanceId)),
    byOptionalRank((item) => originalOrder.get(providerModelKey(item.instanceId, item.slug))),
  ];

  return Arr.sort(items, Order.combineAll(orders));
}
