import type { PreviewStreamInstall } from "@nabla-engine/client-runtime/preview/server-browser-stream";

const megabytes = (bytes: number) => Math.round(bytes / 1_000_000);

/** Covers the browser while the server downloads it, which happens once per computer. */
export function BrowserInstallProgress({ install }: { readonly install: PreviewStreamInstall }) {
  const percent = Math.min(100, Math.round((install.downloadedBytes / install.totalBytes) * 100));
  const detail = install.unpacking
    ? "Unpacking…"
    : `${megabytes(install.downloadedBytes)} of ${megabytes(install.totalBytes)} MB`;
  return (
    <div className="visible absolute inset-0 z-20 flex items-center justify-center bg-background p-4 text-center">
      <div className="w-full max-w-56 space-y-2">
        <p className="text-sm font-medium">Installing browser</p>
        <div
          role="progressbar"
          aria-label="Browser download"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          aria-valuetext={detail}
          data-nabla-progress=""
          className="h-1 overflow-hidden rounded-full bg-muted"
        >
          <div
            className="h-full bg-primary transition-[width] duration-200"
            style={{ width: `${percent}%` }}
          />
        </div>
        <p className="text-xs text-muted-foreground tabular-nums">{detail}</p>
      </div>
    </div>
  );
}
