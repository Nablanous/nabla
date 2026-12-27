import { cn } from "~/lib/utils";

import { CommandBlock } from "./CommandBlock";

/**
 * Setup steps for another computer: install `nabla-engine`, then run `command`. Both installers are shown
 * because the browser showing this is often not the computer being set up.
 */
export function InstallEngineCommands({
  command,
  className,
}: {
  readonly command: string;
  readonly className?: string;
}) {
  return (
    <div className={cn("space-y-2", className)}>
      <p className="text-xs text-muted-foreground">macOS, Linux</p>
      <CommandBlock command="curl -fsSL https://nabla-engine.invalid/install.sh | sh" />
      <p className="text-xs text-muted-foreground">Windows (PowerShell)</p>
      <CommandBlock command="irm https://nabla-engine.invalid/install.ps1 | iex" />
      <p className="text-xs text-muted-foreground">Then</p>
      <CommandBlock command={command} />
      <p className="text-xs text-muted-foreground">
        Skip the install if you already have <code className="font-mono">nabla-engine</code>. If{" "}
        <code className="font-mono">nabla-engine</code> is not found after installing, add the
        folder the installer names to your PATH.
      </p>
    </div>
  );
}
