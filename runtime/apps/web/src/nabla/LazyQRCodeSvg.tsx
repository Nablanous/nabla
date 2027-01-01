import type { ComponentProps } from "react";

import type { QRCodeSvg as OriginalQRCodeSvg } from "../components/ui/qr-code";
import { laterPart } from "./laterPart";

const Code = laterPart(() => import("../components/ui/qr-code").then((module) => module.QRCodeSvg));

/** Keeps the QR encoder out of the Chat's first load: its square stands empty until it is here. */
export function QRCodeSvg(props: ComponentProps<typeof OriginalQRCodeSvg>) {
  const size = props.size ?? 128;
  return (
    <div style={{ width: size, height: size }}>
      <Code {...props} />
    </div>
  );
}
