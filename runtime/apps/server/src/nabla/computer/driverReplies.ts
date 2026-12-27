import * as Option from "effect/Option";
import * as Schema from "effect/Schema";

/** The parts of the driver's answers the engine reads. Fields it does not know are left out. */

const Bounds = Schema.Struct({
  x: Schema.Number,
  y: Schema.Number,
  width: Schema.Number,
  height: Schema.Number,
});
export type Bounds = typeof Bounds.Type;

const DriverWindow = Schema.Struct({
  app_name: Schema.String,
  pid: Schema.Number,
  window_id: Schema.Number,
  title: Schema.String,
  bounds: Bounds,
  is_on_screen: Schema.optional(Schema.Boolean),
  minimized: Schema.optional(Schema.Boolean),
  z_index: Schema.optional(Schema.NullOr(Schema.Number)),
});
export type DriverWindow = typeof DriverWindow.Type;

const DriverFrame = Schema.Struct({
  x: Schema.Number,
  y: Schema.Number,
  w: Schema.Number,
  h: Schema.Number,
});
export type DriverFrame = typeof DriverFrame.Type;

const DriverElement = Schema.Struct({
  element_index: Schema.Number,
  element_token: Schema.optional(Schema.NullOr(Schema.String)),
  role: Schema.String,
  /** The control's name, else its value, else its automation id, else its help text. */
  label: Schema.optional(Schema.NullOr(Schema.String)),
  value: Schema.optional(Schema.NullOr(Schema.String)),
  automation_id: Schema.optional(Schema.NullOr(Schema.String)),
  enabled: Schema.optional(Schema.NullOr(Schema.Boolean)),
  selected: Schema.optional(Schema.NullOr(Schema.Boolean)),
  is_password: Schema.optional(Schema.NullOr(Schema.Boolean)),
  depth: Schema.Number,
  /** The nearest control around it. Unnamed wrappers are left out, so depth alone cannot tell. */
  parent_index: Schema.optional(Schema.NullOr(Schema.Number)),
  frame: Schema.optional(Schema.NullOr(DriverFrame)),
  /** What it answers to, such as `invoke`, `set_value` and `scroll`. */
  actions: Schema.optional(Schema.NullOr(Schema.Array(Schema.String))),
});
export type DriverElement = typeof DriverElement.Type;

const DriverObservation = Schema.Struct({
  role: Schema.String,
  label: Schema.optional(Schema.NullOr(Schema.String)),
  value: Schema.optional(Schema.NullOr(Schema.String)),
  automation_id: Schema.optional(Schema.NullOr(Schema.String)),
  depth: Schema.Number,
  parent_index: Schema.optional(Schema.NullOr(Schema.Number)),
});
export type DriverObservation = typeof DriverObservation.Type;

const WindowState = Schema.Struct({
  window_title: Schema.optional(Schema.NullOr(Schema.String)),
  window_bounds: Schema.optional(Schema.NullOr(Bounds)),
  /** Its dialogs and palettes. What is in them stands in its own tree too. */
  owned_windows: Schema.optional(
    Schema.Array(Schema.Struct({ window_id: Schema.Number, title: Schema.String })),
  ),
  /** Whether it takes input, told only of a window that has such others. */
  window_enabled: Schema.optional(Schema.NullOr(Schema.Boolean)),
  elements: Schema.optional(Schema.Array(DriverElement)),
  observations: Schema.optional(Schema.Array(DriverObservation)),
  /** It lists 500 of them, and prints the rest only in the text form of the tree. */
  observations_truncated: Schema.optional(Schema.NullOr(Schema.Boolean)),
  tree_markdown: Schema.optional(Schema.NullOr(Schema.String)),
  /** The window has more than this. */
  truncated: Schema.optional(Schema.NullOr(Schema.Boolean)),
  screenshot_width: Schema.optional(Schema.NullOr(Schema.Number)),
  screenshot_height: Schema.optional(Schema.NullOr(Schema.Number)),
});
export type WindowState = typeof WindowState.Type;

const StepsReport = Schema.Struct({
  ok: Schema.optional(Schema.Boolean),
  steps: Schema.optional(
    Schema.Array(
      Schema.Struct({
        index: Schema.Number,
        ok: Schema.optional(Schema.NullOr(Schema.Boolean)),
        message: Schema.optional(Schema.NullOr(Schema.String)),
        code: Schema.optional(Schema.NullOr(Schema.String)),
      }),
    ),
  ),
});
export type StepsReport = typeof StepsReport.Type;

const DriverApp = Schema.Struct({
  name: Schema.String,
  kind: Schema.optional(Schema.NullOr(Schema.String)),
  bundle_id: Schema.optional(Schema.NullOr(Schema.String)),
  launch_path: Schema.optional(Schema.NullOr(Schema.String)),
});
export type DriverApp = typeof DriverApp.Type;

const WindowDetails = Schema.Struct({
  exe_path: Schema.optional(Schema.NullOr(Schema.String)),
  windows: Schema.optional(
    Schema.Array(
      Schema.Struct({
        hwnd: Schema.Number,
        class_name: Schema.optional(Schema.NullOr(Schema.String)),
      }),
    ),
  ),
});
export type WindowDetails = typeof WindowDetails.Type;

const read =
  <A, I>(schema: Schema.Codec<A, I>, fallback: A) =>
  (structured: unknown): A =>
    Option.getOrElse(Schema.decodeUnknownOption(schema)(structured), () => fallback);

const readWindowList = read(Schema.Struct({ windows: Schema.Array(DriverWindow) }), {
  windows: [],
});
const readAppList = read(Schema.Struct({ apps: Schema.Array(DriverApp) }), { apps: [] });

export const windowsOf = (structured: unknown) => readWindowList(structured).windows;
/** The apps that can be started. Programs that only run right now are listed without a path. */
export const appsOf = (structured: unknown) =>
  readAppList(structured).apps.filter((app) => (app.launch_path ?? "") !== "");
export const windowStateOf = read(WindowState, {});
export const stepsReportOf = read(StepsReport, {});
export const windowDetailsOf = read(WindowDetails, {});
