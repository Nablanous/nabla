import { EngineWordmark } from "./EngineWordmark";

export function EngineAppIcon(props: { readonly className?: string }) {
  return (
    <EngineWordmark
      aria-hidden="true"
      className={`scale-[0.88] text-foreground ${props.className ?? ""}`}
    />
  );
}
