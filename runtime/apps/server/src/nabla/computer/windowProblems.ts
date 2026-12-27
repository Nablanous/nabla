/** What an agent reads of a step that did not work, behind `Action 3`. */
export const PROBLEMS = {
  app_unresponsive: "got no answer from the app.",
  ax_timeout: "got no answer from the app.",
  background_occluded: "did not get through, as another window covers this one.",
  background_unavailable: "did not get through to this window.",
  element_disabled: "is on something disabled.",
  element_not_visible: "is on something that is not shown. Scroll to it first.",
  foreground_unavailable: "did not get through, as Windows kept this window in the background.",
  hand_missing: "did not run, as a part of Nabla did not start.",
  invalid_element_token: "is on something that is gone.",
  keyboard_kept:
    "did not run, as the app keeps the keyboard in another field. It may not accept what is in there.",
  list_unread: "is on a box whose list cannot be read while it is open. `fill` it instead.",
  menu_missing: "did not press the keys that are for a menu, as none is open.",
  nothing: "found nothing there that takes it.",
  permission_denied: "was refused by Windows. The app may run as administrator.",
  screen_in_use: "did not run, as the person has something else on all of the screen.",
  stale_element_token: "is on something that is gone.",
  stale_geometry: "is on something that is not shown. Scroll to it first.",
  user_busy: "waited for the person, who is using the mouse or keyboard. Try again.",
  window_minimized: "found the window minimised.",
  window_target_not_found: "found the window closed.",
} as const;
const BY_CODE: Readonly<Record<string, string>> = PROBLEMS;

const MAX_NAMES_CHARS = 600;

const clip = (text: string, limit: number) =>
  text.length <= limit ? text : `${text.slice(0, limit - 1)}…`;
export const firstSentences = (text: string) =>
  clip(text.split("\n")[0]!.replace(/\s+/gu, " ").trim(), 240);

const itHas = (names: ReadonlyArray<string>) =>
  names.length === 0
    ? ""
    : ` It has ${clip(names.map((name) => `"${name}"`).join(", "), MAX_NAMES_CHARS)}.`;
export const missingOption = (name: string, options: ReadonlyArray<string>) =>
  `found no option "${name}".${itHas(options)}`;
export const unreadList = (options: ReadonlyArray<string>) =>
  options.length === 0
    ? PROBLEMS.list_unread
    : `did not open the list.${itHas(options)} \`fill\` in one.`;
export const notInMenu = (name: string, items: ReadonlyArray<string>) =>
  `found no "${name}" in the menu.${itHas(items)}`;
export const isMenu = (path: ReadonlyArray<string>, items: ReadonlyArray<string>) =>
  `is on a menu.${itHas(items)} Name one of them too, such as { "menu": "${[...path, items[0]].join(" > ")}" }.`;

const coveredBy = (app: string) =>
  `did not get through, as a window of ${app} covers this one and always stays in front. Ask the person to move it.`;

/** In the driver's words, or in those of the hand. */
export const problemOf = (code: string, text: string): string => {
  if (code === "list_unread") return unreadList(text === "" ? [] : text.split("\n"));
  if (code === "covered_by") return coveredBy(text);
  // The driver's sentence for a missing option ends with the ones there are.
  const [, wanted, options] =
    /has no option '(.*)'; nothing was changed\. Options: \[(.*)\]/su.exec(text) ?? [];
  if (wanted !== undefined && options !== undefined) {
    return `found no option "${wanted}". It has ${clip(options, MAX_NAMES_CHARS)}.`;
  }
  // A step that was tried in the background and then in front names the second reason in its text.
  const known =
    Object.keys(PROBLEMS).findLast((name) => name !== "nothing" && text.includes(name)) ??
    (/foreground retry failed|SendInput/iu.test(text) ? "foreground_unavailable" : code);
  return BY_CODE[known] ?? BY_CODE[code] ?? `did not work: ${firstSentences(text)}`;
};
