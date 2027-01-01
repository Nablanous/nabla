/**
 * `onOpenChange` of a tooltip that repeats its own label: it stays closed while the label is whole.
 * Glyphs taller than their line add a few pixels to its height, and a line that is cut a whole one.
 */
export function onlyWhenCut(
  open: boolean,
  change: { readonly trigger: Element | undefined; readonly cancel: () => void },
): void {
  const { trigger } = change;
  if (
    open &&
    trigger &&
    trigger.scrollWidth <= trigger.clientWidth &&
    trigger.scrollHeight - trigger.clientHeight < 8
  ) {
    change.cancel();
  }
}
