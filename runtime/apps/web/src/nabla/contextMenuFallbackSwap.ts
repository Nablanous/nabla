import type { ContextMenuItem } from "@nabla-engine/contracts";

type FallbackModule = typeof import("../contextMenuFallback");

let loadedModule: FallbackModule | null = null;
let loadPromise: Promise<FallbackModule> | null = null;

function loadFallback(): Promise<FallbackModule> {
  if (loadedModule) return Promise.resolve(loadedModule);
  loadPromise ??= import("../contextMenuFallback").then((module) => {
    loadedModule = module;
    return module;
  });
  return loadPromise;
}

/**
 * Build-time swap for `contextMenuFallback.ts`: state lives solely inside the original module,
 * loaded lazily on first context-menu open.
 */
export function isContextMenuOpen(): boolean {
  return loadedModule ? loadedModule.isContextMenuOpen() : false;
}

export function dismissContextMenu(restoreFocus = true): void {
  loadedModule?.dismissContextMenu(restoreFocus);
}

export async function showContextMenuFallback<T extends string>(
  items: readonly ContextMenuItem<T>[],
  position?: { x: number; y: number },
): Promise<T | null> {
  const module = await loadFallback();
  return module.showContextMenuFallback(items, position);
}
