import { createContext, type ReactNode, useContext } from "react";

/**
 * What a framed settings page (`/nabla/settings/<page>`, interface 6 "Framed settings pages")
 * changes in the upstream panels it renders: rows and sections Nabla owns elsewhere are not drawn,
 * a few keep their place under a Nabla title, and row descriptions stay hidden. Outside such a
 * page there is none.
 */
export interface NablaSettingsEmbed {
  /** Row, section and fold ids (the settings search ids) the page does not draw. */
  readonly hidden: ReadonlySet<string>;
  /** Titles the page gives a row or section in place of upstream's, by the same ids. */
  readonly titles: Readonly<Record<string, string>>;
  /** The first section's id, when its heading only repeats the page's name or its one row: read out, not drawn. */
  readonly bare?: string;
  /** Rows, by search id or plain-text title, whose description moves behind an info button; none when absent. */
  readonly tips?: ReadonlySet<string>;
  /** Row ids whose description reports state or holds a control, so it stays; "all" keeps every one. */
  readonly kept?: ReadonlySet<string> | "all";
}

export const NablaSettingsEmbedContext = createContext<NablaSettingsEmbed | null>(null);

/** A framed settings page's address: the app shell draws no sidebar around it. */
export function isNablaSettingsPagePath(pathname: string): boolean {
  return /^\/nabla\/settings\/[^/]+\/?$/i.test(pathname);
}

/** The framed page's curation, or null on the engine's own Settings and everywhere else. */
export function useNablaSettingsEmbed(): NablaSettingsEmbed | null {
  return useContext(NablaSettingsEmbedContext);
}

export function nablaSettingHidden(
  embed: NablaSettingsEmbed | null,
  id: string | undefined,
): boolean {
  return embed !== null && id !== undefined && embed.hidden.has(id);
}

export function nablaSettingTitle<T>(
  embed: NablaSettingsEmbed | null,
  id: string | undefined,
  title: T,
): T | string {
  return embed !== null && id !== undefined && Object.hasOwn(embed.titles, id)
    ? embed.titles[id]!
    : title;
}

export function nablaSettingBare(
  embed: NablaSettingsEmbed | null,
  id: string | undefined,
): boolean {
  return id !== undefined && embed?.bare === id;
}

/**
 * Where a row's description goes on a framed page. A row with a search id is a setting whose
 * name says enough, so its description goes unless the page keeps it; a row without one shows
 * state (an empty list, an error) and keeps it. Keybinding rows carry search anchors, so their
 * page keeps every description.
 */
export function nablaSettingDescription(
  embed: NablaSettingsEmbed | null,
  id: string | undefined,
  title: ReactNode,
  description: ReactNode,
): { readonly inline: ReactNode; readonly tip: ReactNode } {
  if (embed === null || !description) return { inline: description, tip: null };
  const key = id ?? (typeof title === "string" ? title : undefined);
  if (key !== undefined && embed.tips?.has(key)) return { inline: null, tip: description };
  if (id === undefined || embed.kept === "all" || embed.kept?.has(id)) {
    return { inline: description, tip: null };
  }
  return { inline: null, tip: null };
}
