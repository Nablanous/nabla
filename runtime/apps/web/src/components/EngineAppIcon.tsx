// Nabla: the app icon is the Nabla mark on a white plate, like Nabla's own favicons.
import appIconUrl from "../../../../assets/nabla/nabla-web-apple-touch-180.png";

export function EngineAppIcon(props: { readonly className?: string }) {
  return <img src={appIconUrl} alt="" className={props.className} />;
}
