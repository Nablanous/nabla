/** A module of the app that Nabla's native build replaces with a light one of ours (D927). */
export interface NativeSwap {
  /** Both are paths under `src/`. */
  readonly original: string;
  readonly replacement: string;
  /** Swapped only where these files import it, so the replacement has just what they use. */
  readonly onlyIn?: ReadonlyArray<string>;
  /** Our own files under `src/nabla/` read the original unless it has no place in Nabla at all. */
  readonly inNablaToo?: true;
}

/**
 * The type checker sees only the originals, so `nabla/nativeSwaps.test.ts` holds each pair together:
 * a replacement exports what its original does, with the same constants and lookups.
 */
export const NATIVE_SWAPS: ReadonlyArray<NativeSwap> = [
  // Nabla owns the page's theme; the app's palettes (and `culori`) never run inside it.
  {
    original: "hooks/useTheme.ts",
    replacement: "nabla/nativeTheme.ts",
    inNablaToo: true,
  },
  {
    original: "themePalette.ts",
    replacement: "nabla/nativeThemePaletteStub.ts",
    onlyIn: ["components/chat/ModelMentionChip.tsx", "hooks/useSettings.ts"],
  },
  // The bodies of these load when they are first shown.
  {
    original: "components/chat/ThreadDetailsPanel.tsx",
    replacement: "nabla/threadDetailsPanelSwap.tsx",
  },
  {
    original: "components/chat/ExpandedImageDialog.tsx",
    replacement: "nabla/expandedImageDialogSwap.tsx",
    onlyIn: ["components/ChatView.tsx"],
  },
  {
    original: "components/chat/ComposerAttachmentStrip.tsx",
    replacement: "nabla/composerAttachmentStripSwap.tsx",
  },
  {
    original: "components/chat/ComposerCommandMenu.tsx",
    replacement: "nabla/composerCommandMenuSwap.tsx",
  },
  {
    original: "components/chat/ModelPickerContent.tsx",
    replacement: "nabla/modelPickerContentSwap.tsx",
  },
  {
    original: "components/sidebar/SidebarThreadRow.tsx",
    replacement: "nabla/sidebarThreadRowSwap.tsx",
  },
  {
    original: "contextMenuFallback.ts",
    replacement: "nabla/contextMenuFallbackSwap.ts",
  },
  {
    original: "components/chat/SplitPaneWorkspace.tsx",
    replacement: "nabla/focusSplitPaneSwap.ts",
    onlyIn: ["components/Sidebar.tsx"],
  },
];

/**
 * The brand icons drawn before the Chat's first use. The build takes these from
 * `nabla/coreIcons.tsx`, so the other brands' artwork in `components/Icons.tsx` loads later.
 */
export const CORE_BRAND_ICONS: ReadonlyArray<string> = [
  "ACPRegistryIcon",
  "AnthropicIcon",
  "AntigravityIcon",
  "ClaudeAI",
  "LinuxIcon",
  "OllamaIcon",
  "OpenAI",
  "OpenRouterIcon",
  "UltrafastIcon",
];
