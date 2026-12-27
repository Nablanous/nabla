import { observeVisibleAnimation } from "../lib/visibleAnimation";

/**
 * Nabla's one picture for work under way, drawn as the App's `RunningArc`: a short arc going round a
 * faint ring. It stands where no word can; every other state is said by a word or a number.
 */
export function NablaRunningArc({ label, size = 11 }: { label?: string; size?: number }) {
  return (
    <svg
      ref={observeVisibleAnimation}
      data-nabla-running-arc=""
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      strokeWidth={1.75}
      {...(label === undefined ? { "aria-hidden": true } : { role: "img", "aria-label": label })}
      className="shrink-0 motion-safe:visible-animate-spin"
    >
      <path
        d="M8 2.5a5.5 5.5 0 1 1 0 11a5.5 5.5 0 1 1 0-11"
        stroke="var(--secondary-label)"
        strokeOpacity={0.22}
      />
      <path d="M8 2.5A5.5 5.5 0 0 1 13.5 8" stroke="var(--foreground)" strokeLinecap="round" />
    </svg>
  );
}
