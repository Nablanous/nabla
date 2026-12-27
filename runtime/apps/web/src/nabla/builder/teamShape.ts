// Where a team's picture puts its faces and its lines, in px. `tests/surface/test_team_shape.py`
// gives this file and Agent Hub's `teamShape.js` the same input, and Node runs both as they are:
// import nothing here.

export type Point = readonly [x: number, y: number];

/** A cell: its size, the room over its face, and the face. */
export interface Cell {
  readonly w: number;
  readonly h: number;
  readonly pad: number;
  readonly face: number;
}
interface StepCell extends Cell {
  readonly gapX: number;
  readonly gapY: number;
}

export const SHAPE: {
  readonly lead: Cell;
  readonly cell: StepCell;
  readonly tight: StepCell;
  readonly gap: number;
  readonly drop: number;
  readonly perRow: number;
} = {
  lead: { w: 184, h: 122, pad: 8, face: 60 },
  cell: { w: 116, h: 122, pad: 10, face: 44, gapX: 24, gapY: 6 },
  /** For steps three or more deep. */
  tight: { w: 116, h: 92, pad: 8, face: 36, gapX: 24, gapY: 4 },
  gap: 4,
  drop: 36,
  perRow: 6,
} as const;

const RADIUS = 12;
// How far a line that goes around stands over the faces, and over another such line.
const LANE = 20;
const LANE_STEP = 14;

const n2 = (value: number) => Math.round(value * 100) / 100;
const between = (a: Point, b: Point) => Math.hypot(b[0] - a[0], b[1] - a[1]);

/** A path through `points` with its corners rounded.
 * @public compared with the App's copy in tests/surface/test_team_shape.py */
export function bend(points: ReadonlyArray<Point>, radius = RADIUS): string {
  let path = "";
  for (const [index, point] of points.entries()) {
    const prev = points[index - 1];
    const next = points[index + 1];
    if (prev === undefined) {
      path += `M${n2(point[0])} ${n2(point[1])}`;
      continue;
    }
    const before = between(prev, point);
    const after = next === undefined ? 0 : between(point, next);
    const r = Math.min(radius, before / 2, after / 2);
    if (next === undefined || r < 0.5) {
      path += `L${n2(point[0])} ${n2(point[1])}`;
      continue;
    }
    const enter: Point = [
      point[0] - ((point[0] - prev[0]) / before) * r,
      point[1] - ((point[1] - prev[1]) / before) * r,
    ];
    const leave: Point = [
      point[0] + ((next[0] - point[0]) / after) * r,
      point[1] + ((next[1] - point[1]) / after) * r,
    ];
    path += `L${n2(enter[0])} ${n2(enter[1])}Q${n2(point[0])} ${n2(point[1])} ${n2(leave[0])} ${n2(leave[1])}`;
  }
  return path;
}

export interface TreeShape {
  readonly lead: { readonly x: number; readonly y: number };
  readonly cells: ReadonlyArray<{ readonly x: number; readonly y: number }>;
  readonly path: string;
  readonly width: number;
  readonly height: number;
}

/** A lead and its `count` members, up to `perRow` side by side; more of them share the rows evenly. */
export function treeShape(
  count: number,
  {
    lead = SHAPE.lead,
    cell = SHAPE.cell,
    gap = SHAPE.gap,
    drop = SHAPE.drop,
    perRow = SHAPE.perRow,
  }: {
    readonly lead?: Cell;
    readonly cell?: Cell;
    readonly gap?: number;
    readonly drop?: number;
    readonly perRow?: number;
  } = {},
): TreeShape {
  const rows = Math.max(1, Math.ceil(count / perRow));
  const each = Math.max(1, Math.ceil(count / rows));
  const rowWidth = (size: number) => size * cell.w + (size - 1) * gap;
  // The lines to the second row and on pass on the left.
  const rail = rows > 1 ? 16 : 0;
  const width = Math.max(lead.w, rowWidth(Math.min(each, Math.max(1, count))) + rail * 2);
  const middle = width / 2;
  const cells: Array<{ x: number; y: number }> = [];
  let path = "";
  let height = lead.h;
  for (let row = 0; row * each < count; row += 1) {
    const size = Math.min(each, count - row * each);
    const left = middle - rowWidth(size) / 2;
    const y = lead.h + drop + row * (cell.h + drop);
    const bus = y - drop / 2;
    const trunk = row === 0 ? middle : rail / 2;
    const from: ReadonlyArray<Point> =
      row === 0
        ? [[middle, lead.h]]
        : [
            [middle, lead.h],
            [middle, lead.h + drop / 2],
            [trunk, lead.h + drop / 2],
          ];
    for (let index = 0; index < size; index += 1) {
      const x = left + index * (cell.w + gap);
      const at = x + cell.w / 2;
      const end: Point = [at, y + cell.pad - 6];
      cells.push({ x: n2(x), y });
      path += bend(
        Math.abs(at - trunk) < 1 ? [...from, end] : [...from, [trunk, bus], [at, bus], end],
      );
    }
    height = y + cell.h;
  }
  return { lead: { x: n2(middle - lead.w / 2), y: 0 }, cells, path, width: n2(width), height };
}

export interface FlowPlace {
  readonly id: string;
  readonly col: number;
  /** May be half a cell, where a column has fewer steps than the longest one. */
  readonly row: number;
}

export interface FlowLink {
  readonly from: string;
  readonly to: string;
  /** Sends the work back to an earlier step. */
  readonly back?: boolean;
}

/** An open arrow head at the end of `points`, along the line's last direction. */
function tipOf(points: ReadonlyArray<Point>): string {
  const end = points.at(-1);
  const before = points.at(-2);
  if (end === undefined || before === undefined) return "";
  const length = between(before, end) || 1;
  const [dx, dy] = [(end[0] - before[0]) / length, (end[1] - before[1]) / length];
  const side = (sign: number) =>
    `${n2(end[0] - dx * 4.5 - dy * 4.5 * sign)} ${n2(end[1] - dy * 4.5 + dx * 4.5 * sign)}`;
  return `M${side(1)}L${n2(end[0])} ${n2(end[1])}L${side(-1)}`;
}

/**
 * A workflow's cells and lines. Neighbouring steps are joined face to face; a line that skips a step
 * or goes back passes over the faces. Each link gets its `path`, its arrow `tip` and `at`, where a
 * word on it stands.
 */
export function flowShape<Link extends FlowLink>(
  places: ReadonlyArray<FlowPlace>,
  links: ReadonlyArray<Link> = [],
  { cell = SHAPE.cell }: { readonly cell?: StepCell } = {},
) {
  const spot = new Map(places.map((place) => [place.id, place]));
  const known = links.flatMap((link) => {
    const [a, b] = [spot.get(link.from), spot.get(link.to)];
    return a && b ? [{ link, a, b, over: link.back === true || b.col - a.col !== 1 }] : [];
  });
  const lift = known.some(({ a, b, over }) => over && Math.min(a.row, b.row) > 0) ? LANE + 10 : 0;
  const x = (place: FlowPlace) => place.col * (cell.w + cell.gapX);
  const y = (place: FlowPlace) => place.row * (cell.h + cell.gapY + lift);
  const face = (place: FlowPlace): Point => [
    x(place) + cell.w / 2,
    y(place) + cell.pad + cell.face / 2,
  ];
  const r = cell.face / 2;
  const lanes: Array<{ at: number; low: number; high: number }> = [];
  // A line around rises over every cell it would cross, and over a line already there.
  const lane = (a: FlowPlace, b: FlowPlace, height: number) => {
    const low = Math.min(a.col, b.col);
    const high = Math.max(a.col, b.col);
    const crossed = places.filter((place) => place.col >= low && place.col <= high);
    let at = Math.min(face(a)[1], face(b)[1]) - r - height;
    if (crossed.some((place) => y(place) + cell.pad < at + 4 && y(place) + cell.h > at - 4)) {
      at = Math.min(...crossed.map((place) => face(place)[1])) - r - height;
    }
    while (
      lanes.some((used) => Math.abs(used.at - at) < LANE_STEP && used.low < high && low < used.high)
    ) {
      at -= LANE_STEP;
    }
    lanes.push({ at, low, high });
    return at;
  };
  const drawn = known.map(({ link, a, b, over }) => {
    const [from, to] = [face(a), face(b)];
    if (link.back === true) {
      const top = lane(a, b, LANE);
      const shift = a === b ? 9 : 0;
      const points: ReadonlyArray<Point> = [
        [from[0] + shift, from[1] - r - 5],
        [from[0] + shift, top],
        [to[0] - shift, top],
        [to[0] - shift, to[1] - r - 7],
      ];
      return { link, points, at: [(from[0] + to[0]) / 2, top] as Point };
    }
    const [start, end] = [from[0] + r + 8, to[0] - r - 9];
    const middle = (start + end) / 2;
    if (over) {
      const top = lane(a, b, LANE - 8);
      const points: ReadonlyArray<Point> = [
        [start, from[1]],
        [start + 16, from[1]],
        [start + 16, top],
        [end - 18, top],
        [end - 18, to[1]],
        [end, to[1]],
      ];
      return { link, points, at: [middle, top] as Point };
    }
    const points: ReadonlyArray<Point> =
      Math.abs(from[1] - to[1]) < 1
        ? [
            [start, from[1]],
            [end, to[1]],
          ]
        : [
            [start, from[1]],
            [middle, from[1]],
            [middle, to[1]],
            [end, to[1]],
          ];
    return { link, points, at: [middle, (from[1] + to[1]) / 2] as Point };
  });
  const highest = Math.min(
    0,
    ...drawn.flatMap(({ link, points }) =>
      points.map((point) => point[1] - (link.back === true ? 10 : 2)),
    ),
  );
  const move = ([px, py]: Point): Point => [n2(px), n2(py - highest)];
  return {
    cells: places.map((place) => ({
      id: place.id,
      x: n2(x(place)),
      y: n2(y(place) - highest),
    })),
    links: drawn.map(({ link, points, at }) => {
      const moved = points.map(move);
      return { ...link, path: bend(moved), tip: tipOf(moved), at: move(at) };
    }),
    width: n2(Math.max(...places.map(x)) + cell.w),
    height: n2(Math.max(...places.map(y)) + cell.h - highest),
  };
}
