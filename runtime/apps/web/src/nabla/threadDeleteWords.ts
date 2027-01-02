/** What the delete dialogs say is left. A deleted thread leaves the list for good, but its
 * messages stay in the engine's database on the computer that ran it. */
export function deletedThreadNote(count = 1): string {
  return count === 1
    ? "You can't restore it. Its text stays in Nabla's data on the computer it ran on."
    : "You can't restore them. Their text stays in Nabla's data on the computers they ran on.";
}
