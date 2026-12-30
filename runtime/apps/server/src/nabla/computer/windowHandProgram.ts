// @effect-diagnostics nodeBuiltinImport:off globalTimers:off - its text runs in a plain Node process of its own.

type Ffi = Pick<typeof import("ffi-rs"), "DataType" | "load" | "open">;

interface Point {
  readonly x: number;
  readonly y: number;
}

/** Pixels of the screen. A point is a frame without a size. */
export interface HandFrame extends Point {
  readonly w: number;
  readonly h: number;
}

export interface HandStroke {
  /** Named as the driver names keys. */
  readonly key: string;
  readonly modifiers: ReadonlyArray<string>;
}

/** A menu or a list that was open when its window was last read, with the place of an entry in it. */
export interface OpenMenu {
  readonly frame?: HandFrame;
}

/** What the hand does in a window by Windows' own messages, also while others lie in front of it. */
export interface HandSteps {
  /**
   * Puts the keyboard into a field as a click does, so its app notices when the field is left.
   * With `touch` the mouse is let go elsewhere, so what changes with a click stays as it is.
   */
  readonly enter: {
    readonly frame: HandFrame;
    readonly touch?: boolean;
    /** The caret goes behind all that is in it. */
    readonly atEnd?: boolean;
  };
  /** Puts the caret there in the field that has the keyboard, as it is after typing. */
  readonly toEnd: {};
  /** Takes the keyboard out of a WPF field, which hands over what is in it only then. */
  readonly leave: {};
  readonly click: {
    readonly frame: HandFrame;
    readonly right?: boolean;
    readonly count?: number;
    /** It changes whether it is checked. As the entry of a list, a press may only choose it. */
    readonly toggles?: boolean;
    /**
     * It is scrolled away, so only a button that is a window of its own can be pressed. A tab gets
     * the frame of one beside it then.
     */
    readonly hidden?: boolean;
    /** Only when another field of the window has the keyboard, which a click takes from it. */
    readonly ifEditing?: boolean;
    /** It opens a menu or a list, which closes when the mouse is taken from it. */
    readonly opens?: boolean;
    /** It is in such a menu, which is a window of its own. */
    readonly popup?: boolean;
    /** Only in a control that is a window of its own, which can lie behind other windows. */
    readonly natively?: boolean;
    /** It is that one of the tabs beside it, some of which a narrow control hides. */
    readonly tab?: number;
  };
  /**
   * Presses keys in what has the keyboard in the window, or gets it for that. With `natively` only
   * in a control that is a window of its own, as some others take no keys that are sent to them.
   * With `forMenu` they are for a menu: the one that the step before was to open, or an open one.
   */
  readonly keys: {
    readonly strokes: ReadonlyArray<HandStroke>;
    readonly into?: HandSteps["enter"] | undefined;
    readonly natively?: boolean;
    readonly forMenu?: true | OpenMenu;
  };
  readonly type: {
    readonly text: string;
    readonly into?: HandSteps["enter"] | undefined;
    readonly natively?: boolean;
  };
  /**
   * Opens the list of a combo box that Windows draws, or closes it when it is open. A box of an
   * older kind only gets its options named.
   */
  readonly drop: { readonly frame: HandFrame; readonly close?: boolean };
  /** Sets such a box to the option at a place in its list, and closes that. */
  readonly choose: { readonly frame: HandFrame; readonly option: number };
  /** Names what is in the menu bar that Windows draws, or in the menu at a place in it. */
  readonly menu: { readonly at: ReadonlyArray<number> };
  /** Runs the command at such a place. */
  readonly command: { readonly at: ReadonlyArray<number> };
  /** Tells what is in the menus that Windows draws and that are open, such as after a right click. */
  readonly listMenus: {};
  /** Goes to the entry with this number among those, and presses it. */
  readonly pick: { readonly entry: number };
  /** Closes the menus and lists that are open. One that the app draws takes Escape for each level. */
  readonly closeMenus: OpenMenu & { readonly levels?: number };
  /** Waits until the tree in a frame has scrolled to what was just pressed in it. */
  readonly rest: { readonly frame: HandFrame };
  /** Closes the window as the button in its title bar does. */
  readonly close: {};
  /**
   * Brings it in front of the other windows, also one that is minimised, and leaves the keyboard
   * with the person. Those of Nabla itself among `aside` move off it if they are always in front.
   */
  readonly show: { readonly at?: HandFrame; readonly aside?: ReadonlyArray<number> };
  /** The actual owner of a top-level window, even when another program hosts it. */
  readonly owner: {};
  /** Puts it back below the first of these windows that is still there. */
  readonly hide: { readonly under: ReadonlyArray<number> };
  /**
   * Has Windows run its app at full speed, and the programs that read it. Those that the person
   * does not look at get the slow cores, where a window takes several times as long to read. Any
   * step does so for its app, and a while after the last one all is as it was.
   */
  readonly hurry: { readonly helpers: ReadonlyArray<number> };
  /** Remembers where its controls are that are windows of their own, and what they read. */
  readonly note: {};
  /**
   * Whether the control in a frame is what it was at such a note, by its place and its name. Its
   * app gets a moment to take out what it `had` before, as after a press that saves a form.
   */
  readonly stands: {
    readonly note: number;
    readonly frame: HandFrame;
    readonly name: string;
    readonly had?: string | undefined;
  };
  /**
   * Tells whether its app did anything since this was last asked, and waits for that: with its
   * controls, with what is in them, or by a window that came up.
   */
  readonly watch: { readonly within: number };
}

/** One of these with what it takes. */
export type HandCall = {
  readonly [Name in keyof HandSteps]: { readonly hand: Name; readonly args: HandSteps[Name] };
}[keyof HandSteps];

export interface HandResult {
  readonly ok: boolean;
  /** What was in the way. Most of these words are the driver's. */
  readonly code?:
    | "app_unresponsive"
    | "background_occluded"
    | "element_disabled"
    | "hand_missing"
    | "keyboard_kept"
    | "list_unread"
    | "menu_missing"
    | "nothing"
    | "permission_denied"
    | "screen_in_use"
    | "stale_geometry"
    | "window_minimized"
    | "window_target_not_found";
  readonly owner?: { readonly id: number; readonly pid: number };
  /** The windows that were in front of one that was shown, the nearest first. */
  readonly under?: ReadonlyArray<number>;
  /** The window that is always in front of it, where it could not be shown. */
  readonly over?: number;
  readonly names?: ReadonlyArray<string>;
  readonly entries?: ReadonlyArray<HandMenuEntry>;
  /** The number of a note, where there was something to remember. */
  readonly note?: number;
  /** The field still holds what it had. */
  readonly isKept?: boolean;
  /** The app did something, as far as that can be told. */
  readonly hasChanged?: boolean;
  /**
   * After any step, that a menu is open which the driver does not list: one that Windows draws, or
   * a context menu of WPF, which nobody can read.
   */
  readonly menu?: "listed" | "unread";
}

/** An entry of an open menu. Those of a menu that opened at an entry come right after that. */
export interface HandMenuEntry {
  readonly name: string;
  readonly depth: number;
  readonly frame: HandFrame;
  readonly isOff: boolean;
  readonly isChecked: boolean;
  /** It opens one more menu. */
  readonly opens: boolean;
}

type Steps = {
  readonly [Name in keyof HandSteps]: (window: number, step: HandSteps[Name]) => HandResult;
};

/** Self-contained, as the process that runs it only gets its text. */
export const makeHand = (ffi: Ffi, wait: (ms: number) => void) => {
  const { DataType, load, open } = ffi;
  const { I32, I64, U32, U8Array: Bytes, Void } = DataType;
  for (const library of ["kernel32", "shell32", "user32"])
    open({ library, path: `${library}.dll` });
  const native =
    (funcName: string, retType: number, paramsType: ReadonlyArray<number>, library = "user32") =>
    (...paramsValue: ReadonlyArray<unknown>) =>
      Number(
        load({
          library,
          funcName,
          retType,
          paramsType: [...paramsType],
          paramsValue: [...paramsValue],
        }),
      );
  const attachThreads = native("AttachThreadInput", I32, [U32, U32, I32]);
  const captionOf = native("InternalGetWindowText", I32, [I64, Bytes, I32]);
  const charKey = native("VkKeyScanW", DataType.I16, [U32]);
  const childAt = native("ChildWindowFromPointEx", I64, [I64, I64, U32]);
  const className = native("GetClassNameW", I32, [I64, Bytes, I32]);
  const closeHandle = native("CloseHandle", I32, [I64], "kernel32");
  const dotsPerInch = native("GetDpiForWindow", U32, [I64]);
  const doubleClickTime = native("GetDoubleClickTime", U32, []);
  const dpiOf = native("GetWindowDpiAwarenessContext", I64, [I64]);
  const foreground = native("GetForegroundWindow", I64, []);
  const getCapture = native("GetCapture", I64, []);
  const getKeys = native("GetKeyboardState", I32, [Bytes]);
  const guiInfo = native("GetGUIThreadInfo", I32, [U32, Bytes]);
  const isEnabled = native("IsWindowEnabled", I32, [I64]);
  const isMinimized = native("IsIconic", I32, [I64]);
  const isVisible = native("IsWindowVisible", I32, [I64]);
  const menuIn = native("GetSubMenu", I64, [I64, I32]);
  const menuItemId = native("GetMenuItemID", I32, [I64, I32]);
  const menuItemRect = native("GetMenuItemRect", I32, [I64, I64, U32, Bytes]);
  const menuItemState = native("GetMenuState", I32, [I64, U32, U32]);
  const menuOf = native("GetMenu", I64, [I64]);
  const menuSize = native("GetMenuItemCount", I32, [I64]);
  const menuText = native("GetMenuStringW", I32, [I64, U32, Bytes, I32, U32]);
  const monitorInfo = native("GetMonitorInfoW", I32, [I64, Bytes]);
  const monitorOf = native("MonitorFromWindow", I64, [I64, U32]);
  const myThread = native("GetCurrentThreadId", U32, [], "kernel32");
  const near = native("GetWindow", I64, [I64, U32]);
  const notify = native("NotifyWinEvent", Void, [U32, I64, I32, I32]);
  const openProcess = native("OpenProcess", I64, [U32, I32, U32], "kernel32");
  const place = native("SetWindowPos", I32, [I64, I64, I32, I32, I32, I32, U32]);
  const post = native("PostMessageW", I32, [I64, U32, I64, I64]);
  const presence = native("SHQueryUserNotificationState", I32, [Bytes], "shell32");
  const processInfo = native("GetProcessInformation", I32, [I64, I32, Bytes, U32], "kernel32");
  const releaseCapture = native("ReleaseCapture", I32, []);
  const rootOf = native("GetAncestor", I64, [I64, U32]);
  const scanOf = native("MapVirtualKeyW", U32, [U32, U32]);
  const send = native("SendMessageTimeoutW", I64, [I64, U32, I64, I64, U32, U32, Bytes]);
  const sendText = native("SendMessageTimeoutW", I64, [I64, U32, I64, Bytes, U32, U32, Bytes]);
  const setCapture = native("SetCapture", I64, [I64]);
  const setFocus = native("SetFocus", I64, [I64]);
  const setKeys = native("SetKeyboardState", I32, [Bytes]);
  const setProcessInfo = native("SetProcessInformation", I32, [I64, I32, Bytes, U32], "kernel32");
  const shellWindow = native("GetShellWindow", I64, []);
  const showSoon = native("ShowWindowAsync", I32, [I64, I32]);
  const styleOf = native("GetWindowLongW", I32, [I64, I32]);
  const threadOf = native("GetWindowThreadProcessId", U32, [I64, Bytes]);
  const toClient = native("ScreenToClient", I32, [I64, Bytes]);
  const toScreen = native("ClientToScreen", I32, [I64, Bytes]);
  const useDpi = native("SetThreadDpiAwarenessContext", I64, [I64]);
  const windowAt = native("WindowFromPoint", I64, [I64]);
  const windowRect = native("GetWindowRect", I32, [I64, Bytes]);

  const SETFOCUS = 0x0007;
  const GETTEXT = 0x000d;
  const GETTEXTLENGTH = 0x000e;
  const SETHOTKEY = 0x0032;
  const GETHOTKEY = 0x0033;
  const EM_SETSEL = 0x00b1;
  const BM_CLICK = 0x00f5;
  const KEYDOWN = 0x0100;
  const CHAR = 0x0102;
  const COMMAND = 0x0111;
  const SYSCOMMAND = 0x0112;
  const HSCROLL = 0x0114;
  const CANCELMODE = 0x001f;
  const CB_GETCOUNT = 0x0146;
  const CB_GETCURSEL = 0x0147;
  const CB_GETLBTEXT = 0x0148;
  const CB_GETLBTEXTLEN = 0x0149;
  const CB_SETCURSEL = 0x014e;
  const CB_SHOWDROPDOWN = 0x014f;
  const CB_GETDROPPEDSTATE = 0x0157;
  const CB_GETMINVISIBLE = 0x1702;
  const LB_SETCURSEL = 0x0186;
  const LB_GETCOUNT = 0x018b;
  const LB_ITEMFROMPOINT = 0x01a9;
  const SC_CLOSE = 0xf060;
  const INITMENUPOPUP = 0x0117;
  const UNINITMENUPOPUP = 0x0125;
  const BY_POSITION = 0x0400;
  const GETMENU = 0x01e1;
  const MENU_CLASS = "#32768";
  const LVM_GETIMAGELIST = 0x1002;
  const LVM_GETITEMCOUNT = 0x1004;
  const LVM_GETNEXTITEM = 0x100c;
  const LVM_ENSUREVISIBLE = 0x1013;
  const LVM_GETEXTENDEDLISTVIEWSTYLE = 0x1037;
  const TVM_GETCOUNT = 0x1105;
  const TVM_GETNEXTITEM = 0x110a;
  const TVM_ENSUREVISIBLE = 0x1114;
  const MOVE = 0x0200;
  const STATE_CHANGED = 0x800a;
  const PER_MONITOR = -4;
  const POWER_THROTTLING = 4;
  const NEXT = 2;
  const ABOVE = 3;
  const CHILD = 5;
  const POPUP = 6;
  const VK: Readonly<Record<string, number>> = {
    backspace: 8,
    tab: 9,
    return: 13,
    shift: 16,
    ctrl: 17,
    alt: 18,
    escape: 27,
    space: 32,
    pageup: 33,
    pagedown: 34,
    end: 35,
    home: 36,
    left: 37,
    up: 38,
    right: 39,
    down: 40,
    insert: 45,
    delete: 46,
    f10: 121,
  };
  /** What looks held with a key: Windows tells the left one from the right one, and WPF asks so. */
  const HELD: Readonly<Record<string, ReadonlyArray<number>>> = {
    shift: [16, 0xa0],
    ctrl: [17, 0xa2],
    alt: [18, 0xa4],
  };
  /** ctrl+alt+shift+F24, which no keyboard has. */
  const MARK = 0x0787;
  const TOPMOST = 0x0008;
  /** Always in front of the others, or without a surface for the mouse. */
  const NOT_PLAIN = TOPMOST | 0x0020;
  const TITLE_BAR = 0x00c0_0000;
  /** Windows and controls that drop the keys that are sent to them. */
  const KEYLESS = /^(?:ApplicationFrame|Chrome_|Microsoft\.UI|Tk|WinUI|Windows\.UI)/u;
  /** Not moved, not resized, not made active, and done by its app, which may hang. */
  const IN_PLACE = 0x0001 | 0x0002 | 0x0010 | 0x4000;
  /** Moved, and nothing else. */
  const MOVED = 0x0001 | 0x0004 | 0x0010 | 0x0200 | 0x4000;
  /** Between a window that steps aside and what it lay on. */
  const GAP = 12;
  /** How long an app may take to move the keyboard into a field, or out of one. */
  const ENTER_MS = 500;
  /** How long the caret may take to show in a field of WPF. One that only shows a text has none. */
  const CARET_MS = 150;
  /** How long an app that is not busy may take to see what was posted to it. */
  const PASS_MS = 200;
  /** Some apps work for a moment on what a field had, and nothing may go on meanwhile. */
  const BUSY_MS = 3_000;
  const SHOW_MS = 300;
  /** How long an app that is not busy may take to show a menu that a key opened. */
  const MENU_MS = 60;
  /** How long it may take to empty its fields once a press has saved what was in them. */
  const RESET_MS = 400;
  /** A window with more controls than this is read again instead. */
  const MAX_PARTS = 400;
  /** The most that is looked at of a text. */
  const MAX_TEXT = 4_000;
  /** Where a button sees that the mouse was not let go on it. */
  const AWAY = { x: -2_000, y: -2_000 };

  const failed = (code: NonNullable<HandResult["code"]>): HandResult => ({ ok: false, code });
  const DONE: HandResult = { ok: true };
  const sent = (isSent: boolean) => (isSent ? DONE : failed("permission_denied"));

  // Frames are pixels of the screen, also those of apps that Windows scales itself. It converts the
  // places in what is posted to them as well.
  useDpi(PER_MONITOR);

  /** A point as Windows takes it by value: the lower half is x. */
  const packed = ({ x, y }: Point) => y * 2 ** 32 + (x >>> 0);
  const inMessage = ({ x, y }: Point) => ((y & 0xffff) << 16) | (x & 0xffff);
  const converted = (convert: typeof toClient, hwnd: number, { x, y }: Point) => {
    const bytes = Buffer.alloc(8);
    bytes.writeInt32LE(x, 0);
    bytes.writeInt32LE(y, 4);
    convert(hwnd, bytes);
    return { x: bytes.readInt32LE(0), y: bytes.readInt32LE(4) };
  };
  const middle = ({ x, y, w, h }: HandFrame) => ({
    x: Math.round(x + w / 2),
    y: Math.round(y + h / 2),
  });
  const contains = (frame: HandFrame, { x, y }: Point) =>
    x >= frame.x - 2 &&
    y >= frame.y - 2 &&
    x <= frame.x + frame.w + 2 &&
    y <= frame.y + frame.h + 2;
  const nameOf = (hwnd: number) => {
    const bytes = Buffer.alloc(512);
    return bytes.toString("utf16le", 0, 2 * className(hwnd, bytes, 256));
  };
  /** What runs at full speed now, with how it had asked to be run before. */
  const hurried = new Map<number, { readonly handle: number; readonly earlier: Buffer }>();
  const hurry = (pid: number) => {
    if (hurried.has(pid)) return;
    const handle = openProcess(0x0200 | 0x1000, 0, pid);
    // One that an administrator runs stays as it is.
    if (handle === 0) return;
    const earlier = Buffer.alloc(12);
    earlier.writeUInt32LE(1, 0);
    processInfo(handle, POWER_THROTTLING, earlier, 12);
    const now = Buffer.from(earlier);
    // That it says how fast it runs, and that this is not slower than it could.
    now.writeUInt32LE((earlier.readUInt32LE(4) | 1) >>> 0, 4);
    now.writeUInt32LE((earlier.readUInt32LE(8) & ~1) >>> 0, 8);
    setProcessInfo(handle, POWER_THROTTLING, now, 12);
    hurried.set(pid, { handle, earlier });
  };
  const relax = () => {
    for (const { handle, earlier } of hurried.values()) {
      setProcessInfo(handle, POWER_THROTTLING, earlier, 12);
      closeHandle(handle);
    }
    hurried.clear();
  };
  const isWpf = (hwnd: number) => nameOf(hwnd).startsWith("HwndWrapper[");
  const isCombo = (hwnd: number) => /combobox(?!ex)/iu.test(nameOf(hwnd));
  const isTable = (hwnd: number) =>
    /^(?:TListView$|(?:WindowsForms10\.)?SysListView32)/u.test(nameOf(hwnd));
  const isTabs = (hwnd: number) => /TabControl|^TPageControl$/u.test(nameOf(hwnd));
  const isTree = (hwnd: number) =>
    /^(?:TTreeView$|(?:WindowsForms10\.)?SysTreeView32)/u.test(nameOf(hwnd));
  const frameIn = (corners: Buffer): HandFrame => {
    const [x, y] = [corners.readInt32LE(0), corners.readInt32LE(4)];
    return { x, y, w: corners.readInt32LE(8) - x, h: corners.readInt32LE(12) - y };
  };
  const frameOf = (hwnd: number) => {
    const corners = Buffer.alloc(16);
    windowRect(hwnd, corners);
    return frameIn(corners);
  };
  /** Whether a control is what a row stands for or a part of it, and not the table around it. */
  const isPart = (hwnd: number, frame: HandFrame) => {
    const own = frameOf(hwnd);
    const slack = 6;
    return (
      own.x >= frame.x - slack &&
      own.y >= frame.y - slack &&
      own.x + own.w <= frame.x + frame.w + slack &&
      own.y + own.h <= frame.y + frame.h + slack
    );
  };

  const appOf = (hwnd: number) => {
    const bytes = Buffer.alloc(4);
    const thread = threadOf(hwnd, bytes);
    return { thread, pid: bytes.readUInt32LE(0) };
  };
  /** Where a window is as its app counts, which may know nothing of the scale of the screen. */
  const ownFrameOf = (hwnd: number) => {
    useDpi(dpiOf(hwnd));
    const own = frameOf(hwnd);
    useDpi(PER_MONITOR);
    return own;
  };
  /** How many pixels of the screen one of the pixels takes that an app counts in. */
  const scaleOf = (hwnd: number) => {
    const [{ w }, own] = [frameOf(hwnd), ownFrameOf(hwnd)];
    return own.w === 0 ? 1 : w / own.w;
  };
  const keyboardOf = (window: number) => {
    const bytes = Buffer.alloc(72);
    bytes.writeUInt32LE(72, 0);
    guiInfo(appOf(window).thread, bytes);
    const [active = 0, focus = 0] = [8, 16].map((at) => Number(bytes.readBigInt64LE(at)));
    // The menu of the title bar moves and closes the window. Windows Forms and WPF tell of none.
    const flags = bytes.readUInt32LE(4);
    const menu = (flags & 8) !== 0 ? "title" : (flags & 4) !== 0 ? "bar" : undefined;
    const [capture = 0, menuOwner = 0] = [24, 32].map((at) => Number(bytes.readBigInt64LE(at)));
    const state = { active, focus, menu, capture, menuOwner };
    const caretWindow = Number(bytes.readBigInt64LE(48));
    if (caretWindow === 0) return { ...state, caret: undefined };
    // Windows gives this place as the app counts it.
    const scale = scaleOf(caretWindow);
    const caret = {
      x: Math.round(scale * bytes.readInt32LE(56)),
      y: Math.round((scale * (bytes.readInt32LE(60) + bytes.readInt32LE(68))) / 2),
    };
    return { ...state, caret: converted(toScreen, caretWindow, caret) };
  };
  /** Its answer, once the app is done with what it is doing. Undefined when that takes too long. */
  const ask = (hwnd: number, message: number, wide = 0, long = 0) => {
    const answer = Buffer.alloc(8);
    const isAnswered = send(hwnd, message, wide, long, 0x0002, BUSY_MS, answer) !== 0;
    return isAnswered ? Number(answer.readBigInt64LE(0)) : undefined;
  };
  /** Waits until something is so. The time that the app is busy with something does not count. */
  const until = (hwnd: number, limit: number, isDone: () => boolean) => {
    const end = performance.now() + 2 * BUSY_MS;
    for (let idle = 0; ;) {
      const asked = performance.now();
      if (isDone()) return true;
      if (idle >= limit || asked >= end || ask(hwnd, 0) === undefined) return false;
      if (performance.now() - asked > 15) continue;
      // Even the shortest wait takes Windows 15 ms.
      if (idle > 10) wait(4);
      idle += performance.now() - asked;
    }
  };
  /**
   * Lets the app work off what was posted to it, as what the driver sends next would overtake that.
   * A mark goes behind it, the only one that says so in every app: a hot key for the window.
   */
  const pass = (hwnd: number) => {
    const window = rootOf(hwnd, 2);
    const hotKey = () => ask(window, GETHOTKEY) ?? 0;
    until(window, PASS_MS, () => hotKey() !== MARK);
    const own = hotKey();
    post(window, SETHOTKEY, MARK, 0);
    until(window, PASS_MS, () => hotKey() === MARK);
    post(window, SETHOTKEY, own, 0);
  };

  /**
   * Where a row is pressed. A table may only take that on the name in its first column, which
   * comes after a check mark of 16 pixels if there is one.
   */
  const spotIn = (hwnd: number, frame: HandFrame) => {
    const point = middle(frame);
    const hasColumns = isTable(hwnd) && (styleOf(hwnd, -16) & 3) === 1;
    const style = hasColumns ? ask(hwnd, LVM_GETEXTENDEDLISTVIEWSTYLE) : undefined;
    if (style === undefined || (style & 0x20) !== 0) return point;
    const mark = (ask(hwnd, LVM_GETIMAGELIST, 2) ?? 0) === 0 ? 0 : 16;
    const x = frame.x + ((mark + 6) * scaleOf(hwnd) * dotsPerInch(hwnd)) / 96;
    return { x: Math.min(point.x, Math.round(x)), y: point.y };
  };

  /** The innermost window at a point, whatever lies in front of it. */
  const deepest = (window: number, point: Point) => {
    let hwnd = window;
    for (let depth = 0; depth < 32; depth += 1) {
      const next = childAt(hwnd, packed(converted(toClient, hwnd, point)), 0x0001 | 0x0004);
      if (next === 0 || next === hwnd) break;
      hwnd = next;
    }
    return hwnd;
  };
  /** All windows in one that are not hidden, each before those in it. */
  function* partsOf(window: number): Generator<number> {
    for (let hwnd = near(window, CHILD); hwnd !== 0; hwnd = near(hwnd, NEXT)) {
      if (isVisible(hwnd) === 0) continue;
      yield hwnd;
      yield* partsOf(hwnd);
    }
  }
  interface Part {
    readonly hwnd: number;
    readonly place: string;
    readonly text: string;
  }
  /** All of them from the front to the back. Windows knows this without asking the app. */
  const outlineOf = (window: number): ReadonlyArray<Part> => {
    const parts: Array<Part> = [];
    const bytes = Buffer.alloc(512);
    for (const hwnd of partsOf(window)) {
      if (parts.length === MAX_PARTS) return [];
      const { x, y, w, h } = frameOf(hwnd);
      const text = bytes.toString("utf16le", 0, 2 * captionOf(hwnd, bytes, 256));
      parts.push({ hwnd, place: [x, y, w, h].join(), text });
    }
    return parts;
  };
  const notes = new Map<number, { readonly id: number; readonly parts: ReadonlyArray<Part> }>();
  /** A name without the mark of its access key, and without the colon behind a label. */
  const plain = (text: string) =>
    text
      .replaceAll(/&(.)/gu, "$1")
      .replace(/\s*[:：]?\s*$/u, "")
      .toLowerCase();
  /** What is in a field, which its app has to say. A password stays with the person. */
  const textIn = (hwnd: number) => {
    if ((styleOf(hwnd, -16) & 0x20) !== 0 && /edit/iu.test(nameOf(hwnd))) return "";
    const length = Math.min(ask(hwnd, GETTEXTLENGTH) ?? 0, MAX_TEXT);
    const bytes = Buffer.alloc(2 * length + 2);
    sendText(hwnd, GETTEXT, length + 1, bytes, 0x0002, BUSY_MS, Buffer.alloc(8));
    return bytes.toString("utf16le", 0, 2 * length);
  };
  /** How much is in a control, as far as its app says so in no time. */
  const amountIn = (hwnd: number) => {
    if (isTable(hwnd)) return ask(hwnd, LVM_GETITEMCOUNT);
    if (isTree(hwnd)) return ask(hwnd, TVM_GETCOUNT);
    if (isCombo(hwnd)) return ask(hwnd, CB_GETCURSEL);
    const name = nameOf(hwnd);
    if (/listbox/iu.test(name)) return ask(hwnd, LB_GETCOUNT);
    return /edit/iu.test(name) ? textIn(hwnd) : undefined;
  };
  /** How a window is, unless it has no controls that are windows of their own, or too many. */
  const stateOf = (window: number) => {
    const parts = outlineOf(window);
    if (parts.length === 0) return undefined;
    const cameUp = [near(window, POPUP), keyboardOf(window).active].filter(
      (hwnd) => hwnd !== window,
    );
    const inside = parts.map(({ hwnd, place, text }) => [
      place,
      text,
      isEnabled(hwnd),
      amountIn(hwnd),
    ]);
    return JSON.stringify([isEnabled(window), cameUp, inside]);
  };
  const watched = new Map<number, string | undefined>();
  /** The control in a frame when it is a window of its own, also one that is scrolled away. */
  const partIn = (window: number, frame: HandFrame) => {
    const inFront = deepest(window, middle(frame));
    if (inFront !== window && isPart(inFront, frame)) return inFront;
    for (const hwnd of partsOf(window)) {
      const { w, h } = frameOf(hwnd);
      if (isPart(hwnd, frame) && 2 * w * h >= frame.w * frame.h) return hwnd;
    }
    return undefined;
  };
  /** The same for a combo box. The text in one that can be edited is a window of its own. */
  const comboIn = (window: number, frame: HandFrame) => {
    const part = partIn(window, frame) ?? 0;
    return [part, rootOf(part, 1)].find(isCombo);
  };
  /** What a combo box offers, unless its app draws the options itself. */
  const optionsIn = (combo: number) => {
    const style = styleOf(combo, -16);
    const count = (style & 0x30) !== 0 && (style & 0x0200) === 0 ? 0 : ask(combo, CB_GETCOUNT);
    return Array.from({ length: Math.min(count ?? 0, 200) }, (_, option) => {
      const length = ask(combo, CB_GETLBTEXTLEN, option) ?? 0;
      const bytes = Buffer.alloc(2 * Math.max(length, 0) + 2);
      sendText(combo, CB_GETLBTEXT, option, bytes, 0x0002, BUSY_MS, Buffer.alloc(8));
      return bytes.toString("utf16le", 0, bytes.length - 2);
    });
  };
  /** Makes a tab the first that shows, as the two small arrows of its control do. */
  const showTab = (window: number, { y }: Point, tab: number) => {
    const [control] = [...partsOf(window)]
      .filter(isTabs)
      .map((hwnd) => ({ hwnd, top: frameOf(hwnd).y, bottom: frameOf(hwnd).y + frameOf(hwnd).h }))
      .filter(({ top, bottom }) => y >= top && y <= bottom)
      .map(({ hwnd, top, bottom }) => ({ hwnd, inset: Math.min(y - top, bottom - y) }))
      .toSorted((left, right) => left.inset - right.inset);
    if (control === undefined) return failed("nothing");
    ask(control.hwnd, HSCROLL, tab * 0x1_0000 + 4);
    return failed("stale_geometry");
  };
  /** What a real click at a point would reach. Undefined when that is another window. */
  const shownAt = (window: number, point: Point) => {
    const hwnd = windowAt(packed(point));
    return hwnd !== 0 && rootOf(hwnd, 2) === window ? hwnd : undefined;
  };
  /**
   * Where a click reaches a field that another window lies on in part, its middle if that is free.
   * Its far end is left out, as a field may have a button of its own there.
   */
  const freeSpot = (window: number, frame: HandFrame) => {
    const { x, y, w, h } = frame;
    const others = [0.5, 0.2, 0.8].flatMap((down) =>
      [0.5, 0.25, 0.08, 0.75].map((across) => ({
        x: Math.round(x + w * across),
        y: Math.round(y + h * down),
      })),
    );
    return [middle(frame), ...others].find((point) => shownAt(window, point) !== undefined);
  };
  /** The part of its screen that the taskbar leaves free. */
  const workAreaOf = (hwnd: number): HandFrame => {
    const info = Buffer.alloc(40);
    info.writeUInt32LE(info.length, 0);
    monitorInfo(monitorOf(hwnd, 2), info);
    const at = (offset: number) => info.readInt32LE(offset);
    return { x: at(20), y: at(24), w: at(28) - at(20), h: at(32) - at(24) };
  };
  /** Moves a window as little as it takes to be off the first of these frames that it can. */
  const moveOff = (hwnd: number, frames: ReadonlyArray<HandFrame>) => {
    const own = frameOf(hwnd);
    const area = workAreaOf(hwnd);
    const right = area.x + area.w - own.w;
    const bottom = area.y + area.h - own.h;
    const x = Math.max(area.x, Math.min(own.x, right));
    const y = Math.max(area.y, Math.min(own.y, bottom));
    const way = (to: Point) => Math.abs(to.x - own.x) + Math.abs(to.y - own.y);
    for (const frame of frames) {
      const [spot] = [
        { x: frame.x - own.w - GAP, y },
        { x: frame.x + frame.w + GAP, y },
        { x, y: frame.y - own.h - GAP },
        { x, y: frame.y + frame.h + GAP },
      ]
        .filter((to) => to.x >= area.x && to.x <= right && to.y >= area.y && to.y <= bottom)
        .toSorted((one, other) => way(one) - way(other));
      if (spot !== undefined) return place(hwnd, 0, spot.x, spot.y, 0, 0, MOVED) !== 0;
    }
    return false;
  };
  /** The list, the menu or the other window of the same app that lies there. */
  const ownOver = (window: number, point: Point) => {
    const hwnd = windowAt(packed(point));
    const isOther = hwnd !== 0 && rootOf(hwnd, 2) !== window;
    return isOther && appOf(hwnd).pid === appOf(window).pid ? hwnd : undefined;
  };
  /** The menu or the list that is open there. A palette that lies there has a title bar. */
  const popupAt = (window: number, point: Point) => {
    const over = ownOver(window, point);
    const isOpen = over !== undefined && (styleOf(over, -16) & TITLE_BAR) !== TITLE_BAR;
    return isOpen ? over : undefined;
  };
  /** The menus and lists of the app that are open in front of one of its windows. */
  const popupsOf = (window: number) => {
    const { pid } = appOf(window);
    const popups: Array<number> = [];
    for (let next = near(window, ABOVE); next !== 0; next = near(next, ABOVE)) {
      const isPlain = (styleOf(next, -16) & TITLE_BAR) !== TITLE_BAR;
      if (isPlain && isVisible(next) !== 0 && appOf(next).pid === pid) popups.push(next);
    }
    return popups;
  };
  interface MenuState {
    /** The popups that were there before the last step for a menu, and what that has to bring up. */
    earlier: ReadonlyArray<number>;
    awaited: "menu" | "bar" | "context" | undefined;
    /** The last context menu of WPF. */
    context: number;
    /** What `listMenus` told last. */
    listed: ReadonlyArray<{ readonly menu: number; readonly place: number; readonly name: string }>;
  }
  const menuStates = new Map<number, MenuState>();
  const menuStateOf = (window: number): MenuState => {
    const known = menuStates.get(window);
    if (known !== undefined) return known;
    const state: MenuState = { earlier: [], awaited: undefined, context: 0, listed: [] };
    menuStates.set(window, state);
    return state;
  };
  const opensMenu = (window: number) => {
    const state = menuStateOf(window);
    return until(window, MENU_MS, () => {
      const opened = popupsOf(window).filter((popup) => !state.earlier.includes(popup));
      if (state.awaited !== "context" || !isWpf(window)) return opened.length > 0;
      // It has the mouse while it takes the keys, and without that they go to the window below.
      const { capture } = keyboardOf(window);
      state.context = opened.includes(capture) ? capture : 0;
      return state.context !== 0;
    });
  };
  /** The menu that is open in front of a window, unless the driver lists what is in it. */
  const menuOver = (window: number): Pick<HandResult, "menu"> => {
    const { capture, menu } = keyboardOf(window);
    if (menu !== undefined) return { menu: "listed" };
    return capture !== 0 && capture === menuStateOf(window).context ? { menu: "unread" } : {};
  };
  /** Whether a menu or a list is still there, as the person may have closed it. */
  const isStillOpen = (window: number, { frame }: OpenMenu) =>
    menuOver(window).menu !== undefined ||
    (frame !== undefined &&
      popupsOf(window).some(
        // Those of WPF slide into place, so their entries may have told a wrong one.
        (popup) => isWpf(popup) || contains(frameOf(popup), middle(frame)),
      ));
  /** Closes the menus that Windows draws. Only the window that they belong to can do that. */
  const endMenus = (window: number) => {
    const { menu, menuOwner } = keyboardOf(window);
    if (menu === undefined) return;
    ask(menuOwner || window, CANCELMODE);
    until(window, MENU_MS, () => keyboardOf(window).menu === undefined);
  };
  /** What F10 did. A window without a menu bar is not left in the menu of its title bar. */
  const reached = (window: number) => {
    const { menu } = keyboardOf(window);
    if (menu === "title") endMenus(window);
    // Windows Forms goes to its own bar only in the window that is in front of all others.
    const isTheirs = isWpf(window) || foreground() === window;
    return menu === "bar" || (menu === undefined && isTheirs) ? "bar" : "menu";
  };
  /** What an entry reads, with its shortcut after a tab if it has one. */
  const entryText = (menu: number, place: number) => {
    const bytes = Buffer.alloc(512);
    const length = menuText(menu, place, bytes, 256, BY_POSITION);
    return bytes.toString("utf16le", 0, 2 * length).replaceAll(/&(.)/gu, "$1");
  };
  /** The open menus that Windows draws, each before the one that opened at one of its entries. */
  const openMenus = (window: number) =>
    popupsOf(window)
      .filter((popup) => nameOf(popup) === MENU_CLASS)
      .map((popup) => ({ popup, menu: ask(popup, GETMENU) ?? 0 }))
      .filter(({ menu }) => menu !== 0);
  /** Windows gives the place of an entry as the app counts it. */
  const entryFrame = (popup: number, menu: number, place: number) => {
    const corners = Buffer.alloc(16);
    menuItemRect(0, menu, place, corners);
    const [entry, own, shown] = [frameIn(corners), ownFrameOf(popup), frameOf(popup)];
    const scale = scaleOf(popup);
    return {
      x: Math.round(shown.x + scale * (entry.x - own.x)),
      y: Math.round(shown.y + scale * (entry.y - own.y)),
      w: Math.round(scale * entry.w),
      h: Math.round(scale * entry.h),
    };
  };
  const within = (hwnd: number, point: Point) => inMessage(converted(toClient, hwnd, point));

  /** Runs with the input of its app, which then takes the mouse and keys it is told of for real. */
  const attached = (window: number, run: () => void) => {
    const [me, { thread }] = [myThread(), appOf(window)];
    if (attachThreads(me, thread, 1) === 0) return false;
    try {
      run();
      return true;
    } finally {
      attachThreads(me, thread, 0);
    }
  };
  /** Runs while some keys look held in an app, which has to last until it has seen all of that. */
  const holding = (hwnd: number, held: ReadonlyArray<number>, run: () => void) => {
    const [down, free] = [Buffer.alloc(256), Buffer.alloc(256)];
    getKeys(down);
    down.copy(free);
    for (const key of held) {
      down[key] = 0x80;
      free[key] = 0;
    }
    try {
      setKeys(down);
      run();
      pass(hwnd);
    } finally {
      setKeys(free);
    }
  };

  /** A button of the mouse that looks held in an app until it has seen what is sent to it here. */
  const whileHeld = (hwnd: number, key: number, send: () => boolean) => {
    let isSent = false;
    const isThere = attached(hwnd, () =>
      holding(hwnd, [key], () => {
        isSent = send();
      }),
    );
    return isThere ? isSent : send();
  };

  const messagesOf = (right: boolean) =>
    right
      ? { down: 0x0204, up: 0x0205, twice: 0x0206, key: 2 }
      : { down: 0x0201, up: 0x0202, twice: 0x0203, key: 1 };
  const pressed = { tree: 0, restsAt: 0 };
  /**
   * Tables and trees scroll to what was pressed in them once that can be no double click any more,
   * and by then the next press is under way. Told to do it now, only a tree does it again later.
   */
  const comeToRest = (hwnd: number) => {
    if (isTable(hwnd)) {
      const row = ask(hwnd, LVM_GETNEXTITEM, -1, 1) ?? -1;
      if (row >= 0) ask(hwnd, LVM_ENSUREVISIBLE, row);
    } else if (isTree(hwnd)) {
      const entry = ask(hwnd, TVM_GETNEXTITEM, 9) ?? 0;
      if (entry !== 0) ask(hwnd, TVM_ENSUREVISIBLE, 0, entry);
      pressed.tree = hwnd;
      pressed.restsAt = performance.now() + doubleClickTime() + 60;
    }
  };
  /**
   * All at once, as a move that leaves the control in between makes links and lists let go. With
   * `isHeld` its button looks held while the app takes the press.
   */
  const tap = (hwnd: number, point: Point, right = false, count = 1, isHeld = false) => {
    const at = within(hwnd, point);
    const { down, up, twice, key } = messagesOf(right);
    let isSent = post(hwnd, MOVE, 0, at) !== 0;
    for (let turn = 0; turn < count; turn += 1) {
      const start = () => post(hwnd, turn === 1 ? twice : down, key, at) !== 0;
      isSent &&= isHeld ? whileHeld(hwnd, key, start) : start();
      isSent &&= post(hwnd, up, 0, at) !== 0;
    }
    pass(hwnd);
    comeToRest(hwnd);
    return isSent;
  };
  /** WPF takes the mouse only while its button looks held and the window has it. */
  const press = (hwnd: number, point: Point, right = false, isAway = false, isKept = false) => {
    const at = within(hwnd, point);
    const { down, up, key } = messagesOf(right);
    return attached(hwnd, () => {
      setCapture(hwnd);
      holding(hwnd, [key], () => {
        post(hwnd, MOVE, key, at);
        post(hwnd, down, key, at);
        if (isAway) post(hwnd, MOVE, key, inMessage(AWAY));
      });
      post(hwnd, up, 0, isAway ? inMessage(AWAY) : at);
      pass(hwnd);
      // A menu or a list needs it as long as that is open, and may have it in another window.
      if (!isKept && getCapture() === hwnd) releaseCapture();
    });
  };

  const codeOf = (name: string): { readonly key: number; readonly shift: boolean } | undefined => {
    const own = VK[name] ?? (/^f\d+$/u.test(name) ? 111 + Number(name.slice(1)) : undefined);
    if (own !== undefined) return { key: own, shift: false };
    const typed = charKey(name.charCodeAt(0));
    // The upper half says what else is held to get this character. Beyond shift, no key has it.
    return typed === -1 || typed >> 8 > 1
      ? undefined
      : { key: typed & 0xff, shift: typed >> 8 === 1 };
  };
  const stroke = (hwnd: number, key: number, isUp: boolean, isAlt = false) => {
    // The keys that the number pad has as well.
    const isExtended = key >= 33 && key <= 46;
    const flags = (isExtended ? 0x0100_0000 : 0) + (isAlt ? 0x2000_0000 : 0);
    const state = (scanOf(key, 0) << 16) + flags + 1;
    // Windows tells these two as keys for itself. Only so do fields leave F10 to the menu bar.
    const isSystem = isAlt || key === VK.f10;
    const message = KEYDOWN + (isUp ? 1 : 0) + (isSystem ? 4 : 0);
    return post(hwnd, message, key, isUp ? state + 0xc000_0000 : state) !== 0;
  };
  const strike = (hwnd: number, key: number) => stroke(hwnd, key, false) && stroke(hwnd, key, true);
  /**
   * The control of a window that has the keyboard. An app in the background gets it back first. A
   * shortcut works without one, as the window itself knows them all.
   */
  const typedInto = (window: number, natively = false, isShortcut = false) => {
    if (natively && (near(window, CHILD) === 0 || KEYLESS.test(nameOf(window)))) return undefined;
    const takes = (hwnd: number) =>
      !natively || ((isShortcut || hwnd !== window) && !KEYLESS.test(nameOf(hwnd)));
    const own = () => {
      const { focus } = keyboardOf(window);
      return focus !== 0 && rootOf(focus, 2) === window ? focus : undefined;
    };
    const focus = own();
    if (focus !== undefined) return takes(focus) ? focus : undefined;
    attached(window, () => setFocus(window));
    const given = own();
    if (given !== undefined && takes(given)) return given;
    attached(window, () => setFocus(0));
    return undefined;
  };

  /** Uses the menu at a place in the menu bar, which many apps only fill as it opens. */
  const inMenu = (
    window: number,
    at: ReadonlyArray<number>,
    use: (menu: number) => HandResult,
  ): HandResult => {
    let menu = menuOf(window);
    const opened: Array<number> = [];
    for (const place of at) {
      if (menu !== 0) menu = menuIn(menu, place);
      if (menu === 0) break;
      ask(window, INITMENUPOPUP, menu, place);
      opened.push(menu);
    }
    const result = menu === 0 ? failed("nothing") : use(menu);
    for (const closed of opened.toReversed()) ask(window, UNINITMENUPOPUP, closed, 0);
    return result;
  };
  /**
   * Whether the person has a film, a game or a talk on all of the screen. Windows says so of every
   * desktop without a taskbar, too.
   */
  const isScreenInUse = () => {
    const state = Buffer.alloc(4);
    return shellWindow() !== 0 && presence(state) === 0 && [2, 3, 4].includes(state.readInt32LE(0));
  };

  /** Why a window takes no input any more: a question came up, or it was closed. */
  const refused = (window: number) =>
    failed(appOf(window).pid === 0 ? "window_target_not_found" : "element_disabled");
  /** Why the keyboard is not where it should be, which can be that the app keeps it. */
  const kept = (window: number) => {
    if (isEnabled(window) === 0) return refused(window);
    // Of other apps nobody knows whether the field takes it at all.
    const isNet = /^(?:HwndWrapper\[|WindowsForms10\.)/u.test(nameOf(window));
    return failed(isNet ? "keyboard_kept" : "nothing");
  };
  const enterWpf = (
    window: number,
    hwnd: number,
    { frame, touch = false }: HandSteps["enter"],
  ): HandResult => {
    // The caret says where the keyboard is, as the fields are no windows of their own.
    const isIn = () => {
      const { caret } = keyboardOf(window);
      return caret !== undefined && contains(frame, caret);
    };
    if (isIn()) return DONE;
    const point = freeSpot(window, frame);
    if (point === undefined) return failed("background_occluded");
    if (!press(hwnd, point, false, touch)) return failed("permission_denied");
    if (touch) return DONE;
    until(window, CARET_MS, () => isIn() || isEnabled(window) === 0);
    if (isIn()) return DONE;
    return isEnabled(window) === 0 ? refused(window) : failed("nothing");
  };

  /**
   * Gives a control the keyboard without a click. The app hears of it first, as it may ask something
   * before it lets go of the field it is in, and the call after that only returns once it is answered.
   */
  const moveKeyboard = (window: number, hwnd: number) => {
    post(hwnd, SETFOCUS, 0, 0);
    pass(hwnd);
    return isEnabled(window) !== 0 && attached(window, () => setFocus(hwnd));
  };
  /**
   * Turns the check mark of an entry of a list on or off. A click may only choose the entry, or do
   * both, so it is chosen from the one beside it with an arrow key, and the space bar does the rest.
   */
  const toggleEntry = (window: number, list: number, point: Point): HandResult => {
    const hasKeyboard = () => keyboardOf(window).focus === list;
    if (!hasKeyboard() && !moveKeyboard(window, list)) return refused(window);
    if (!until(window, ENTER_MS, hasKeyboard)) return kept(window);
    // Only the places in mouse messages are converted, so this one has to be as the app counts.
    const [place, scale] = [converted(toClient, list, point), scaleOf(list)];
    const own = { x: Math.round(place.x / scale), y: Math.round(place.y / scale) };
    const entry = (ask(list, LB_ITEMFROMPOINT, 0, inMessage(own)) ?? 0) & 0xffff;
    const isFirst = entry === 0 && (ask(list, LB_GETCOUNT) ?? 0) > 1;
    ask(list, LB_SETCURSEL, isFirst ? 1 : entry - 1);
    const isSent = strike(list, isFirst ? VK.up! : VK.down!) && strike(list, VK.space!);
    pass(list);
    return sent(isSent);
  };

  const enter: Steps["enter"] = (window, step) => {
    const { frame, touch = false } = step;
    const at = deepest(window, middle(frame));
    if (isWpf(at)) return enterWpf(window, at, step);
    // A cell is a part of its table, which has the keyboard for all of them.
    const hwnd = partIn(window, frame);
    if (hwnd === undefined) return failed("nothing");
    if (isEnabled(hwnd) === 0) return failed("element_disabled");
    const isIn = () => {
      const { focus } = keyboardOf(window);
      return focus === hwnd || (focus !== 0 && isPart(focus, frame));
    };
    pass(hwnd);
    if (isIn()) return DONE;
    const point = middle(frameOf(hwnd));
    const name = nameOf(hwnd);
    // A click there would press it, and a field was meant.
    if (!touch && /button/iu.test(name)) return failed("nothing");
    if (/^combobox/iu.test(name)) return failed("nothing");
    if (/^windowsforms10\.combobox\./iu.test(name)) {
      // A click would open its list.
      if (!moveKeyboard(window, hwnd)) return refused(window);
    } else if (touch) {
      const { down, up, key } = messagesOf(false);
      whileHeld(hwnd, key, () => post(hwnd, down, key, within(hwnd, point)) !== 0);
      post(hwnd, up, 0, inMessage(AWAY));
      // Let go outside of it, a check box of Windows Forms goes on looking pressed.
      if (/^windowsforms10\.button\./iu.test(name)) post(hwnd, CANCELMODE, 0, 0);
    } else if (!tap(hwnd, point)) return failed("permission_denied");
    until(window, ENTER_MS, () => isIn() || isEnabled(window) === 0);
    pass(hwnd);
    return isIn() ? DONE : kept(window);
  };

  const click = (window: number, step: HandSteps["click"]): HandResult => {
    const { frame, right, count = 1, toggles, hidden, ifEditing, opens, popup, tab } = step;
    let point = middle(frame);
    if (ifEditing === true) {
      typedInto(window);
      const { caret } = keyboardOf(window);
      const isElsewhere = caret !== undefined && !contains(frame, caret);
      if (!isElsewhere || ownOver(window, point) !== undefined) return failed("nothing");
    }
    if (tab !== undefined && (hidden === true || !isTabs(deepest(window, point)))) {
      return showTab(window, point, tab);
    }
    const over = popup === true ? popupAt(window, point) : undefined;
    if (popup === true && over === undefined) return failed("nothing");
    const shown = hidden === true ? undefined : (over ?? shownAt(window, point));
    const part = over ?? (hidden === true ? partIn(window, frame) : deepest(window, point));
    if (part === undefined) return failed("nothing");
    if (toggles === true && !isPart(part, frame)) {
      const isList = /^windowsforms10\.listbox\./iu.test(nameOf(part));
      return isList ? toggleEntry(window, part, point) : failed("nothing");
    }
    if (isPart(part, frame) && isEnabled(part) === 0) return failed("element_disabled");
    point = spotIn(part, frame);
    if (step.natively === true) {
      const isOwn = part !== window && !KEYLESS.test(nameOf(part));
      return isOwn ? sent(tap(part, point, right, count)) : failed("nothing");
    }
    if (shown !== undefined && isWpf(shown)) {
      for (let turn = 0; turn < count; turn += 1) {
        if (!press(shown, point, right, false, opens)) return failed("permission_denied");
      }
      return DONE;
    }
    // A radio button of Windows Forms takes a click by itself when it gets the keyboard, unless a
    // button of the mouse is held then, and its app would hear of two.
    if (shown !== undefined) return sent(tap(shown, point, right, count, toggles));
    const name = isPart(part, frame) && right !== true && count === 1 ? nameOf(part) : "";
    const inside = middle(frameOf(part));
    if (/^button$/iu.test(name)) return sent(tap(part, inside));
    if (!/^windowsforms10\.button\./iu.test(name)) {
      return failed(hidden === true ? "nothing" : "background_occluded");
    }
    // Windows Forms takes a click only where the button shows, and this message anywhere. A check
    // box would take it although its app still keeps the keyboard in another field.
    const entered = enter(window, { frame: frameOf(part), touch: true });
    if (entered.code === "element_disabled") return entered;
    if (!entered.ok && toggles === true) return entered;
    const isSent = post(part, BM_CLICK, 0, 0) !== 0;
    pass(part);
    return sent(isSent);
  };

  const steps: Steps = {
    enter: (window, step) => {
      const entered = enter(window, step);
      return entered.ok && step.atEnd === true ? steps.toEnd(window, {}) : entered;
    },
    toEnd: (window) => {
      const { focus, caret } = keyboardOf(window);
      if (focus === 0 || rootOf(focus, 2) !== window) return DONE;
      if (/edit/iu.test(nameOf(focus))) {
        const length = ask(focus, GETTEXTLENGTH) ?? 0;
        ask(focus, EM_SETSEL, length, length);
      } else if (caret !== undefined && isWpf(focus)) {
        steps.keys(window, { strokes: [{ key: "end", modifiers: ["ctrl"] }] });
      }
      return DONE;
    },
    leave: (window) => {
      const focus = typedInto(window);
      const { caret: earlier } = keyboardOf(window);
      if (focus === undefined || earlier === undefined || !isWpf(focus)) return DONE;
      strike(focus, VK.tab!);
      const isOut = () => {
        const { caret } = keyboardOf(window);
        return caret === undefined || caret.x !== earlier.x || caret.y !== earlier.y;
      };
      return until(window, ENTER_MS, isOut) ? DONE : kept(window);
    },
    click: (window, step) => {
      if (step.right !== true) return click(window, step);
      const state = menuStateOf(window);
      state.awaited = "context";
      state.earlier = popupsOf(window);
      const result = click(window, step);
      if (result.ok) opensMenu(window);
      return result;
    },
    keys: (window, { strokes, into, natively, forMenu }) => {
      const codes = strokes.map(({ key }) => codeOf(key));
      if (codes.includes(undefined)) return failed("nothing");
      const isForOpen = typeof forMenu === "object";
      if (isForOpen && !isStillOpen(window, forMenu)) return failed("menu_missing");
      const entered = into === undefined ? DONE : steps.enter(window, into);
      if (!entered.ok) return entered;
      const state = menuStateOf(window);
      state.awaited = forMenu === true ? (state.awaited ?? "menu") : undefined;
      for (const [at, { key, modifiers }] of strokes.entries()) {
        const code = codes[at]!;
        if (isEnabled(window) === 0) return refused(window);
        const isAlt = modifiers.includes("alt");
        const isArrow = code.key >= VK.left! && code.key <= VK.down!;
        const isShortcut = /^f\d/u.test(key) || modifiers.some((held) => held !== "shift");
        if (isShortcut || modifiers.length > 0 || code.key === VK.escape) state.awaited = undefined;
        const isAwaited = state.awaited !== undefined;
        // Without the menu that it is for, Enter would press a button and others change a field.
        if (isAwaited && !(state.awaited === "bar" && isArrow) && !opensMenu(window)) {
          return failed("menu_missing");
        }
        if (!isArrow) state.awaited = undefined;
        const focus = typedInto(window, natively, isShortcut || isAwaited || isForOpen);
        // Those before are through, so all of them again would be too many.
        if (focus === undefined) return failed(at === 0 ? "nothing" : "keyboard_kept");
        const isMnemonic = isAlt && modifiers.length === 1 && /^\p{L}$/u.test(key);
        // A window with controls drops this letter unless one of them got it, no matter which.
        const isDropped = isMnemonic && focus === window && menuOf(window) !== 0;
        const hwnd = (isDropped && near(window, CHILD)) || focus;
        const isF10 = code.key === VK.f10 && !isAlt;
        if (isF10 || isAlt) state.earlier = popupsOf(window);
        if (isMnemonic) state.awaited = "menu";
        else if (isF10) state.awaited = modifiers.length === 0 ? "bar" : "context";
        const others = [...modifiers, ...(code.shift ? ["shift"] : [])];
        // A menu of WPF only opens when it gets the mouse, which first has to be in the window.
        const isForMenu = (isAlt || isF10) && isWpf(hwnd);
        const strikeAll = () => {
          for (const other of others) stroke(hwnd, VK[other]!, false, isAlt);
          stroke(hwnd, code.key, false, isAlt);
          stroke(hwnd, code.key, true, isAlt);
          for (const other of others.toReversed()) stroke(hwnd, VK[other]!, true);
          // The character that opens a menu goes behind all of this once the key is seen.
          if (isAlt) pass(hwnd);
        };
        if (others.length > 0 || isForMenu) {
          const held = others.flatMap((other) => HELD[other] ?? []);
          const isAttached = attached(hwnd, () => {
            if (isForMenu) {
              setCapture(hwnd);
              post(hwnd, MOVE, 0, inMessage(AWAY));
            }
            holding(hwnd, held, strikeAll);
            // F10 alone goes to the bar, and any other one may have been for something else.
            const isUnused = isForMenu && state.awaited !== "bar" && !opensMenu(window);
            if (isUnused && getCapture() === hwnd) releaseCapture();
          });
          if (!isAttached) return failed("permission_denied");
        } else if (!strike(hwnd, code.key)) return failed("permission_denied");
        else pass(hwnd);
        if (state.awaited === "bar" && isF10) state.awaited = reached(window);
      }
      return DONE;
    },
    type: (window, { text, into, natively }) => {
      const entered = into === undefined ? DONE : steps.enter(window, into);
      if (!entered.ok) return entered;
      const hwnd = typedInto(window, natively);
      if (hwnd === undefined) return failed("nothing");
      const units = text.replaceAll("\r\n", "\n");
      for (let at = 0; at < units.length; at += 1) {
        const unit = units.charCodeAt(at);
        const key = unit === 9 ? VK.tab! : unit === 10 || unit === 13 ? VK.return! : undefined;
        const isSent = key === undefined ? post(hwnd, CHAR, unit, 1) !== 0 : strike(hwnd, key);
        if (!isSent) return failed("permission_denied");
        // WPF drops what it is sent before it is done with a key, and Windows keeps at most 10,000
        // messages for an app.
        if (key !== undefined || at % 500 === 499) pass(hwnd);
      }
      pass(hwnd);
      return DONE;
    },
    drop: (window, { frame, close }) => {
      const combo = comboIn(window, frame);
      if (combo === undefined) return failed("nothing");
      if (isEnabled(combo) === 0) return failed("element_disabled");
      const isOpen = () => ask(combo, CB_GETDROPPEDSTATE) === 1;
      const wasOpen = isOpen();
      if (close === true && !wasOpen) return DONE;
      // Only newer boxes know this message. While the list of another one is open, Windows fails to
      // say what is in the window.
      if (!wasOpen && ask(combo, CB_GETMINVISIBLE) === 0) {
        return { ...failed("list_unread"), names: optionsIn(combo) };
      }
      post(combo, CB_SHOWDROPDOWN, wasOpen ? 0 : 1, 0);
      pass(combo);
      // Other apps call something a combo box that knows none of these messages.
      return isOpen() !== wasOpen || isEnabled(window) === 0 ? DONE : failed("nothing");
    },
    choose: (window, { frame, option }) => {
      const combo = comboIn(window, frame);
      if (combo === undefined) return failed("nothing");
      if (isEnabled(combo) === 0) return failed("element_disabled");
      if (ask(combo, CB_SETCURSEL, option) !== option) return failed("nothing");
      ask(combo, CB_SHOWDROPDOWN, 0);
      // Set by a message, it does not tell its app, which hears of a person's choice in this order.
      const id = styleOf(combo, -12) & 0xffff;
      for (const told of [9, 1]) post(rootOf(combo, 1), COMMAND, told * 0x1_0000 + id, combo);
      pass(combo);
      return DONE;
    },
    menu: (window, { at }) =>
      inMenu(window, at, (menu) => ({
        ok: true,
        names: Array.from(
          { length: menuSize(menu) },
          (_, place) => entryText(menu, place).split("\t")[0]!,
        ),
      })),
    command: (window, { at }) =>
      inMenu(window, at.slice(0, -1), (menu) => {
        const place = at.at(-1) ?? 0;
        const id = menuItemId(menu, place);
        // One that opens a menu has no number, and a line between commands has none either.
        if (id === -1 || id === 0) return failed("nothing");
        if ((menuItemState(menu, place, BY_POSITION) & 3) !== 0) return failed("element_disabled");
        return sent(post(window, COMMAND, id & 0xffff, 0) !== 0);
      }),
    listMenus: (window) => {
      const menus = openMenus(window);
      const entries: Array<HandMenuEntry> = [];
      const told: Array<MenuState["listed"][number]> = [];
      const tell = (depth: number) => {
        const { popup, menu } = menus[depth]!;
        for (let place = 0; place < menuSize(menu); place += 1) {
          const below = menuIn(menu, place);
          const state = menuItemState(menu, place, BY_POSITION);
          // The upper half of what opens one more menu counts the entries of that.
          if (below === 0 && (state & 0x0800) !== 0) continue;
          const name = entryText(menu, place);
          entries.push({
            name,
            depth,
            frame: entryFrame(popup, menu, place),
            isOff: (state & 3) !== 0,
            isChecked: (state & 8) !== 0,
            opens: below !== 0,
          });
          told.push({ menu, place, name });
          if (below !== 0 && menus[depth + 1]?.menu === below) tell(depth + 1);
        }
      };
      if (menus.length > 0) tell(0);
      menuStateOf(window).listed = told;
      return { ok: true, entries };
    },
    pick: (window, { entry }) => {
      const { menu = 0, name, place = 0 } = menuStateOf(window).listed[entry] ?? {};
      const menus = openMenus(window);
      const level = menus.findIndex((open) => open.menu === menu);
      if (level < 0 || entryText(menu, place) !== name) return failed("stale_geometry");
      if ((menuItemState(menu, place, BY_POSITION) & 3) !== 0) return failed("element_disabled");
      const strikeThrough = (key: number) => {
        strike(window, key);
        pass(window);
      };
      // Those that opened from it close one by one.
      for (let above = menus.length - 1; above > level; above -= 1) strikeThrough(VK.escape!);
      const isChosen = () => (menuItemState(menu, place, BY_POSITION) & 0x0080) !== 0;
      for (let turn = menuSize(menu); turn >= 0 && !isChosen(); turn -= 1) strikeThrough(VK.down!);
      // The person's own mouse chooses in it as well.
      if (!isChosen()) return failed("stale_geometry");
      strikeThrough(VK.return!);
      // What it runs goes behind the first mark, as the menu closes before that.
      pass(window);
      return DONE;
    },
    closeMenus: (window, step) => {
      const strokes = Array.from({ length: step.levels ?? 0 }, () => ({
        key: "escape",
        modifiers: [],
      }));
      if (keyboardOf(window).menu !== undefined) endMenus(window);
      else if (isStillOpen(window, step)) return steps.keys(window, { strokes });
      return DONE;
    },
    rest: (window, { frame }) => {
      const left = pressed.restsAt - performance.now();
      if (left > 0 && deepest(window, middle(frame)) === pressed.tree) wait(left);
      return DONE;
    },
    close: (window) => sent(post(window, SYSCOMMAND, SC_CLOSE, 0) !== 0),
    show: (window, { at, aside = [] }) => {
      const spots = [0.02, 0.25, 0.5, 0.75, 0.98];
      const points = () => {
        const { x, y, w, h } = frameOf(window);
        return spots.flatMap((across) =>
          spots.map((down) => ({ x: Math.round(x + w * across), y: Math.round(y + h * down) })),
        );
      };
      const isShown = () =>
        isMinimized(window) === 0 &&
        (at ? [middle(at)] : points()).some((point) => shownAt(window, point) !== undefined);
      const coverOf = () => rootOf(windowAt(packed(middle(at ?? frameOf(window)))), 2);
      const isClear = () => {
        if (isShown()) return true;
        const cover = coverOf();
        const mayMove = aside.includes(cover) && (styleOf(cover, -20) & TOPMOST) !== 0;
        if (!mayMove || isMinimized(window) !== 0) return false;
        const { x, y } = middle(at ?? frameOf(window));
        const spot = { x: x - GAP, y: y - GAP, w: 2 * GAP, h: 2 * GAP };
        const frames = at === undefined ? [] : [at, spot];
        if (!moveOff(cover, [frameOf(window), ...frames])) return false;
        until(cover, SHOW_MS, () => coverOf() !== cover);
        return isShown();
      };
      if (isClear()) return DONE;
      if (isScreenInUse()) return failed("screen_in_use");
      const { pid } = appOf(window);
      const under: Array<number> = [];
      for (let next = near(window, ABOVE); next !== 0; next = near(next, ABOVE)) {
        // Below one that is always in front it would become the same, and the driver's own, which
        // lets the mouse through, follows the window it draws a cursor over.
        const isPlain = isVisible(next) !== 0 && (styleOf(next, -20) & NOT_PLAIN) === 0;
        if (isPlain && appOf(next).pid !== pid && under.length < 8) under.push(next);
      }
      if (isMinimized(window) !== 0) {
        showSoon(window, 4);
        until(window, SHOW_MS, () => isMinimized(window) === 0);
      }
      const isAlwaysInFront = (styleOf(window, -20) & NOT_PLAIN) !== 0;
      // In front of everything and then only of what is not always there works in the background.
      place(window, -1, 0, 0, 0, 0, IN_PLACE);
      if (!isAlwaysInFront) place(window, -2, 0, 0, 0, 0, IN_PLACE);
      // A window of its own, such as a palette, stays in front of it for good.
      const isInFront = () =>
        isShown() || (at !== undefined && ownOver(window, middle(at)) !== undefined);
      until(window, SHOW_MS, isInFront);
      const isUp = isClear() || (at !== undefined && freeSpot(window, at) !== undefined);
      // Browsers draw nothing while they are covered, and look again only when something changes.
      notify(STATE_CHANGED, window, 0, 0);
      if (isUp) return { ...DONE, under };
      return { ...failed("background_occluded"), under, over: coverOf() };
    },
    owner: (window) => {
      const id = near(window, 4); // GW_OWNER
      const pid = id === 0 ? 0 : appOf(id).pid;
      return pid === 0 ? failed("nothing") : { ok: true, owner: { id, pid } };
    },
    hurry: (_window, { helpers }) => {
      for (const pid of [process.pid, ...helpers]) hurry(pid);
      return DONE;
    },
    note: (window) => {
      const parts = outlineOf(window);
      if (parts.length === 0) return DONE;
      // No other note has it, also not one of a process that ran before this one.
      const id = performance.timeOrigin + performance.now();
      notes.set(window, { id, parts });
      return { ...DONE, note: id };
    },
    stands: (window, { note, frame, name, had }) => {
      const noted = notes.get(window);
      const part = partIn(window, frame);
      if (part === undefined || noted?.id !== note) return failed("stale_geometry");
      // What the app still has to do after the step before comes first.
      pass(window);
      if (ask(window, 0) === undefined) return failed("app_unresponsive");
      const isAsked = () => isEnabled(window) === 0;
      const isKept =
        had !== undefined && !until(window, RESET_MS, () => isAsked() || textIn(part) !== had);
      if (isAsked()) return refused(window);
      const parts = outlineOf(window);
      const isInPlace =
        parts.length === noted.parts.length &&
        parts.every(({ hwnd, place }, at) => {
          const earlier = noted.parts[at]!;
          return hwnd === earlier.hwnd && place === earlier.place;
        });
      // Its name is on it or on the label beside it. Where it is on neither, all has to read the same.
      const named = noted.parts.map(({ text }) => name !== "" && plain(text) === plain(name));
      const isSame = ({ text }: Part, at: number) =>
        text === noted.parts[at]!.text || (named.includes(true) && !named[at]);
      if (!isInPlace || !parts.every(isSame)) return failed("stale_geometry");
      return { ...DONE, isKept };
    },
    watch: (window, { within }) => {
      const earlier = watched.get(window);
      let state = stateOf(window);
      const hasChanged = () => state !== earlier || (state = stateOf(window)) !== earlier;
      const isTold = earlier !== undefined;
      const result = { ...DONE, hasChanged: isTold && until(window, within, hasChanged) };
      watched.set(window, state);
      return result;
    },
    hide: (window, { under }) => {
      const above = under.find((hwnd) => isVisible(hwnd) !== 0);
      // The person may have gone on in it.
      const isInUse = appOf(foreground()).pid === appOf(window).pid;
      if (isInUse || above === undefined) return failed("nothing");
      const isBelow = () => {
        for (let next = near(window, ABOVE); next !== 0; next = near(next, ABOVE)) {
          if (next === above) return true;
        }
        return false;
      };
      // What was posted before may still bring it to the front.
      ask(window, 0);
      place(window, above, 0, 0, 0, 0, IN_PLACE);
      return until(window, SHOW_MS, isBelow) ? DONE : failed("nothing");
    },
  };

  /** Windows gives the number of a closed window to a new one, which may be of another app. */
  const take = <Name extends keyof HandSteps>(
    { window, pid }: { readonly window: number; readonly pid: number },
    name: Name,
    step: HandSteps[Name],
  ): HandResult => {
    if (appOf(window).pid !== pid) return failed("window_target_not_found");
    if (name === "owner") return steps[name](window, step);
    hurry(pid);
    if (name !== "show" && name !== "hide" && name !== "hurry") {
      if (isMinimized(window) !== 0) return failed("window_minimized");
      if (isEnabled(window) === 0) return failed("element_disabled");
    }
    const result = steps[name](window, step);
    return { ...result, ...menuOver(window) };
  };
  return { take, relax };
};

/** Runs the first line of its input, as Windows takes at most 32,767 characters to start a program. */
export const loadHand = () => {
  let text = "";
  const read = (chunk: string) => {
    text += chunk;
    const end = text.indexOf("\n");
    if (end < 0) return;
    process.stdin.off("data", read);
    process.stdin.unshift(text.slice(end + 1));
    process.getBuiltinModule("node:vm").runInThisContext(JSON.parse(text.slice(0, end)));
  };
  process.stdin.setEncoding("utf8").on("data", read);
};

/** Answers the requests of the engine in the words of the driver, until its input ends. */
export const serveHand = (make: typeof makeHand, ffi: Ffi) => {
  /** An agent thinks this long between two calls at most, as a rule. */
  const RELAX_MS = 60_000;
  const never = new Int32Array(new SharedArrayBuffer(4));
  const hand = make(ffi, (ms) => {
    Atomics.wait(never, 0, 0, ms);
  });
  const answer = (id: number, result: object) =>
    process.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", id, result })}\n`);
  let rest = "";
  let resting: ReturnType<typeof setTimeout> | undefined;
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", (chunk) => {
    const lines = `${rest}${chunk}`.split("\n");
    rest = lines.pop() ?? "";
    for (const line of lines) {
      const { id, method, params } = JSON.parse(line);
      if (id === undefined) continue;
      if (method !== "tools/call") {
        answer(id, {});
        continue;
      }
      const { window, pid, ...step } = params.arguments;
      answer(id, { structuredContent: hand.take({ window, pid }, params.name, step) });
      clearTimeout(resting);
      resting = setTimeout(hand.relax, RELAX_MS);
    }
  });
  process.stdin.on("end", () => {
    hand.relax();
    process.exit();
  });
};
