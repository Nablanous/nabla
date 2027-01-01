import { MonitorIcon } from "lucide-react";

import { useHostSource } from "./builder/useHostSource";
import { readNablaHost } from "./native/host";

/** Another computer of this person whose organizations wait for one press here (interface 6). */
interface NablaOrgOffer {
  readonly id: string;
  readonly computer: string;
  readonly busy: boolean;
  /** What is left to do after a press, in one line. */
  readonly said: string;
}

/** Nabla's list of them, without the rows it cannot act on. */
export function readNablaOrgOffers(payload: unknown): ReadonlyArray<NablaOrgOffer> {
  if (!Array.isArray(payload)) return [];
  return payload.flatMap((row: unknown) => {
    if (typeof row !== "object" || row === null) return [];
    const { id, computer, busy, said } = row as { readonly [key: string]: unknown };
    return typeof id === "string" && typeof computer === "string" && computer.trim() !== ""
      ? [{ id, computer, busy: busy === true, said: typeof said === "string" ? said : "" }]
      : [];
  });
}

/**
 * Below the open threads: my other computers that Chat talks to, but that show Nabla their
 * organizations only once I connect them again (Nabla D887). Their threads are in the personal list
 * until then.
 */
export function NablaOrgOffers() {
  const host = readNablaHost();
  const offers = readNablaOrgOffers(useHostSource(host?.orgOffers));
  return offers.map(({ id, computer, busy, said }) => (
    <div
      key={id}
      role="group"
      aria-label={`Organizations on ${computer}`}
      data-nabla-org-offer=""
      className="px-2.5 py-1.5 text-xs text-sidebar-muted-foreground"
    >
      <div className="flex min-w-0 items-center gap-2">
        <MonitorIcon aria-hidden className="size-3.5 shrink-0" />
        <span className="min-w-0 truncate">Organizations on {computer}</span>
        <button
          type="button"
          aria-disabled={busy}
          onClick={() => {
            if (!busy) host?.connectOrgs?.(id);
          }}
          className="ml-auto shrink-0 cursor-pointer rounded-sm px-1 font-medium text-sidebar-foreground hover:bg-sidebar-row-hover focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring aria-disabled:cursor-default aria-disabled:opacity-60"
        >
          {busy ? "Connecting…" : "Connect"}
        </button>
      </div>
      <p role="status" className="mt-0.5 empty:hidden">
        {said}
      </p>
    </div>
  ));
}
