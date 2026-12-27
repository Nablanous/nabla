// Nabla's native mount of this app (D685 Milestone 3, interface 6 "Native host API"). Nabla's
// frontend imports this entry, by its `@nabla-engine/web/native` alias, into its own React tree.
import "./native/native.css";

export { QRCodeSvg } from "../components/ui/qr-code";
export { nablaSettingsSearch, type NablaSettingsSearchEntry } from "./nablaSettingsSearch";
export type { NablaHost, NablaHostSource, NablaHostViews, NablaTitlebarState } from "./native/host";
export { RuntimeView, type RuntimeViewProps } from "./native/RuntimeView";
export { type NativeRuntimeHandle, startNativeRuntime } from "./native/runtime";
