// Laying a project's dependency graph out in rows (top to bottom) or columns (left to right): what has to happen first
// in the first row, each thing a row after the last thing it waits on. Lines run at right angles through the gaps between
// cards and between rows, never across a card: a line that skips rows keeps a lane of its own through each row it
// crosses, and where lines turn in the gap between two rows each has a level of its own there.

export type Direction = "down" | "right";

export interface LayoutEdge {
  key: string;
  from: number;
  to: number;
}

export interface Point {
  x: number;
  y: number;
}

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Layout {
  cards: Map<number, Box>;
  lines: Map<string, Point[]>;
  // What waits on nothing and nothing waits on, set apart (each card's place, and the area around them).
  apart: Map<number, Box>;
  apartArea: Box | null;
  // The lines that close a circle (drawn going back round the outside).
  back: Set<string>;
}

const CARD_GAP = 48;
const LANE = 8;
const LANE_GAP = 20;
const ROW_GAP_MIN = 60;
const ROW_GAP_PAD = 18;
const LEVEL_GAP = 12;
const PORT_SPREAD = 0.6;
const SWEEPS = 12;
const APART_GAP = 140;
const APART_PAD = 28;

interface Vertex {
  key: string;
  // The card's id; null for a lane a line keeps through a row.
  id: number | null;
  rank: number;
  half: number;
  weight: number;
  above: Segment[];
  below: Segment[];
}

interface Segment {
  edge: string;
  upper: Vertex;
  lower: Vertex;
  out: number;
  in: number;
}

export function layOut(ids: number[], order: (id: number) => number, edges: LayoutEdge[], direction: Direction, card: { w: number; h: number }): Layout {
  const along = direction === "down" ? card.w : card.h;
  const across = direction === "down" ? card.h : card.w;
  const at = (o: number, r: number): Point => (direction === "down" ? { x: o, y: r } : { x: r, y: o });
  const known = new Set(ids);
  const { kept: usable, dropped: back } = splitLoops(
    ids,
    order,
    edges.filter((edge) => known.has(edge.from) && known.has(edge.to) && edge.from !== edge.to),
  );
  const linked = new Set<number>();
  for (const edge of [...usable, ...back]) {
    linked.add(edge.from);
    linked.add(edge.to);
  }
  const shown = ids.filter((id) => linked.has(id)).sort((a, b) => order(a) - order(b));
  const rank = ranksOf(shown, usable, order);

  // Every card, and a lane for each row a line passes through without stopping.
  const vertices = new Map<string, Vertex>();
  const cardVertex = (id: number) => vertices.get(`n${id}`)!;
  for (const id of shown) vertices.set(`n${id}`, { key: `n${id}`, id, rank: rank.get(id)!, half: along / 2, weight: 1, above: [], below: [] });
  const paths = new Map<string, Vertex[]>();
  for (const edge of usable) {
    const path = [cardVertex(edge.from)];
    for (let r = rank.get(edge.from)! + 1; r < rank.get(edge.to)!; r += 1) {
      const lane: Vertex = { key: `d${edge.key}:${r}`, id: null, rank: r, half: LANE / 2, weight: 4, above: [], below: [] };
      vertices.set(lane.key, lane);
      path.push(lane);
    }
    path.push(cardVertex(edge.to));
    for (let index = 0; index + 1 < path.length; index += 1) {
      const segment: Segment = { edge: edge.key, upper: path[index], lower: path[index + 1], out: 0, in: 0 };
      path[index].below.push(segment);
      path[index + 1].above.push(segment);
    }
    paths.set(edge.key, path);
  }

  const rowCount = Math.max(0, ...shown.map((id) => rank.get(id)! + 1));
  const rows: Vertex[][] = Array.from({ length: rowCount }, () => []);
  for (const vertex of vertices.values()) rows[vertex.rank].push(vertex);
  orderRows(rows, order);
  const centre = placeAlong(rows);

  // Where each line leaves a card (spread along its far side, in the order of where the lines go) and comes in. A line
  // closing a circle goes back up round the outside, so it leaves and comes in at the outer end.
  const backOut = new Map<string, number>();
  const backIn = new Map<string, number>();
  for (const vertex of vertices.values()) {
    const outsBack = vertex.id === null ? [] : back.filter((edge) => edge.from === vertex.id);
    const insBack = vertex.id === null ? [] : back.filter((edge) => edge.to === vertex.id);
    const spread = (count: number, index: number) =>
      vertex.id === null || count === 1 ? centre.get(vertex)! : centre.get(vertex)! - (along * PORT_SPREAD) / 2 + (along * PORT_SPREAD * index) / (count - 1);
    const outs = [...vertex.below].sort((a, b) => centre.get(a.lower)! - centre.get(b.lower)!);
    outs.forEach((segment, index) => (segment.out = spread(outs.length + outsBack.length, index)));
    outsBack.forEach((edge, index) => backOut.set(edge.key, spread(outs.length + outsBack.length, outs.length + index)));
    const ins = [...vertex.above].sort((a, b) => centre.get(a.upper)! - centre.get(b.upper)!);
    ins.forEach((segment, index) => (segment.in = spread(ins.length + insBack.length, index)));
    insBack.forEach((edge, index) => backIn.set(edge.key, spread(ins.length + insBack.length, ins.length + index)));
  }

  // In each gap between rows (gap r is under row r; gap -1 above the first): a level for each line that turns there,
  // apart from the others it would run along. Lines going back up take levels of their own after those.
  const levels = new Map<Segment, number>();
  const levelCount = new Map<number, number>();
  for (let r = 0; r + 1 < rowCount; r += 1) {
    const turning = rows[r]
      .flatMap((vertex) => vertex.below)
      .filter((segment) => Math.abs(segment.out - segment.in) > 0.5)
      .sort((a, b) => Math.min(a.out, a.in) - Math.min(b.out, b.in));
    const ends: number[] = [];
    for (const segment of turning) {
      const start = Math.min(segment.out, segment.in);
      let level = ends.findIndex((end) => end < start - 10);
      if (level === -1) level = ends.length;
      ends[level] = Math.max(segment.out, segment.in);
      levels.set(segment, level);
    }
    levelCount.set(r, ends.length);
  }
  const backLevels = new Map<string, { below: [number, number]; above: [number, number] }>();
  const takeLevel = (gap: number): [number, number] => {
    const level = levelCount.get(gap) ?? 0;
    levelCount.set(gap, level + 1);
    return [gap, level];
  };
  for (const edge of back) {
    const below = takeLevel(rank.get(edge.from)!);
    const above = takeLevel(rank.get(edge.to)! - 1);
    backLevels.set(edge.key, { below, above });
  }
  const gapSize = (gap: number) => {
    const count = levelCount.get(gap) ?? 0;
    if (gap < 0 || gap >= rowCount - 1) return count ? 2 * ROW_GAP_PAD + count * LEVEL_GAP : 0;
    return Math.max(ROW_GAP_MIN, 2 * ROW_GAP_PAD + count * LEVEL_GAP);
  };
  const rowStart: number[] = [];
  let cursor = gapSize(-1);
  for (let r = 0; r < rowCount; r += 1) {
    rowStart.push(cursor);
    cursor += across + gapSize(r);
  }
  const levelY = (gap: number, level: number) => {
    const start = gap < 0 ? 0 : rowStart[gap] + across;
    return start + (gapSize(gap) - (levelCount.get(gap) ?? 0) * LEVEL_GAP) / 2 + (level + 0.5) * LEVEL_GAP;
  };

  const cards = new Map<number, Box>();
  const minAlong = Math.min(0, ...[...vertices.values()].map((vertex) => centre.get(vertex)! - vertex.half));
  const shift = -minAlong;
  for (const vertex of vertices.values()) {
    if (vertex.id === null) continue;
    const corner = at(centre.get(vertex)! - vertex.half + shift, rowStart[vertex.rank]);
    cards.set(vertex.id, { ...corner, w: card.w, h: card.h });
  }

  const lines = new Map<string, Point[]>();
  for (const [key, path] of paths) {
    const points: Point[] = [];
    // Where along it is: a turn moves it, and a near-straight run keeps it, so every run is exactly square.
    let current = 0;
    for (let index = 0; index + 1 < path.length; index += 1) {
      const segment = path[index].below.find((candidate) => candidate.edge === key && candidate.lower === path[index + 1])!;
      const r = segment.upper.rank;
      if (index === 0) {
        current = segment.out;
        points.push(at(current + shift, rowStart[r] + across));
      }
      if (levels.has(segment)) {
        const level = levelY(r, levels.get(segment)!);
        points.push(at(current + shift, level), at(segment.in + shift, level));
        current = segment.in;
      }
      points.push(at(current + shift, rowStart[r + 1]));
      // Through a row it does not stop in, in its own lane.
      if (segment.lower.id === null) points.push(at(current + shift, rowStart[r + 1] + across));
    }
    lines.set(key, tidy(points));
  }

  // A line closing a circle: out of its card into the gap below, out past the side of the graph, back up to the gap
  // above the card it goes to, and in.
  const outside = Math.max(0, ...[...vertices.values()].map((vertex) => centre.get(vertex)! + vertex.half)) + shift + 40;
  back.forEach((edge, index) => {
    const lane = outside + index * LEVEL_GAP;
    const { below, above } = backLevels.get(edge.key)!;
    const from = rank.get(edge.from)!;
    const to = rank.get(edge.to)!;
    const down = levelY(below[0], below[1]);
    const up = levelY(above[0], above[1]);
    const out = backOut.get(edge.key)! + shift;
    const into = backIn.get(edge.key)! + shift;
    lines.set(edge.key, tidy([at(out, rowStart[from] + across), at(out, down), at(lane, down), at(lane, up), at(into, up), at(into, rowStart[to])]));
  });
  const laneEdge = back.length ? outside + back.length * LEVEL_GAP : 0;

  // The rest, in a block of their own: beside the graph when it runs down, under it when it runs across.
  const apart = new Map<number, Box>();
  const rest = ids.filter((id) => !linked.has(id)).sort((a, b) => order(a) - order(b));
  let apartArea: Box | null = null;
  if (rest.length) {
    const graphWidth = Math.max(0, ...[...cards.values()].map((box) => box.x + box.w), direction === "down" ? laneEdge : 0);
    const graphHeight = Math.max(0, ...[...cards.values()].map((box) => box.y + box.h), direction === "right" ? laneEdge : 0);
    const columns = direction === "down" ? Math.min(2, rest.length) : Math.max(3, Math.min(rest.length, Math.floor(graphWidth / (card.w + CARD_GAP))));
    const left = direction === "down" && cards.size ? graphWidth + APART_GAP : 0;
    const top = direction === "right" && cards.size ? graphHeight + APART_GAP : 0;
    rest.forEach((id, index) => {
      const column = index % columns;
      const row = Math.floor(index / columns);
      apart.set(id, { x: left + APART_PAD + column * (card.w + CARD_GAP), y: top + APART_PAD + row * (card.h + 24), w: card.w, h: card.h });
    });
    const rowsUsed = Math.ceil(rest.length / columns);
    apartArea = { x: left, y: top, w: 2 * APART_PAD + columns * card.w + (columns - 1) * CARD_GAP, h: 2 * APART_PAD + rowsUsed * card.h + (rowsUsed - 1) * 24 };
  }
  return { cards, lines, apart, apartArea, back: new Set(back.map((edge) => edge.key)) };
}

// A circle leaves no first row: the lines closing circles are set apart (drawn going back round the outside).
function splitLoops(ids: number[], order: (id: number) => number, edges: LayoutEdge[]): { kept: LayoutEdge[]; dropped: LayoutEdge[] } {
  const after = new Map<number, LayoutEdge[]>(ids.map((id) => [id, []]));
  for (const edge of edges) after.get(edge.from)!.push(edge);
  const state = new Map<number, "on" | "done">();
  const dropped = new Set<string>();
  const visit = (id: number) => {
    state.set(id, "on");
    for (const edge of after.get(id)!) {
      const seen = state.get(edge.to);
      if (seen === "on") dropped.add(edge.key);
      else if (seen === undefined) visit(edge.to);
    }
    state.set(id, "done");
  };
  for (const id of [...ids].sort((a, b) => order(a) - order(b))) if (!state.has(id)) visit(id);
  return { kept: edges.filter((edge) => !dropped.has(edge.key)), dropped: edges.filter((edge) => dropped.has(edge.key)) };
}

// Each one a row after the last thing it waits on; what waits on nothing sits just before the first thing waiting on it.
function ranksOf(ids: number[], edges: LayoutEdge[], order: (id: number) => number): Map<number, number> {
  const before = new Map<number, number[]>(ids.map((id) => [id, []]));
  const after = new Map<number, number[]>(ids.map((id) => [id, []]));
  for (const edge of edges) {
    before.get(edge.to)!.push(edge.from);
    after.get(edge.from)!.push(edge.to);
  }
  const waiting = new Map(ids.map((id) => [id, before.get(id)!.length]));
  const sorted: number[] = [];
  let ready = ids.filter((id) => waiting.get(id) === 0).sort((a, b) => order(a) - order(b));
  while (ready.length) {
    const next: number[] = [];
    for (const id of ready) {
      sorted.push(id);
      for (const later of after.get(id)!) {
        waiting.set(later, waiting.get(later)! - 1);
        if (waiting.get(later) === 0) next.push(later);
      }
    }
    ready = next.sort((a, b) => order(a) - order(b));
  }
  const rank = new Map<number, number>();
  for (const id of sorted) rank.set(id, Math.max(0, ...before.get(id)!.map((other) => rank.get(other)! + 1)));
  for (const id of [...sorted].reverse()) {
    if (before.get(id)!.length === 0 && after.get(id)!.length) rank.set(id, Math.min(...after.get(id)!.map((other) => rank.get(other)!)) - 1);
  }
  return rank;
}

// The order across each row with the fewest lines crossing: a few passes each way, putting each one in line with what it
// is joined to, keeping the best.
function orderRows(rows: Vertex[][], order: (id: number) => number) {
  const position = new Map<Vertex, number>();
  const number = () => rows.forEach((row) => row.forEach((vertex, index) => position.set(vertex, index)));
  const firstOrder = (vertex: Vertex): number => (vertex.id !== null ? order(vertex.id) : firstOrder(vertex.above[0]?.upper ?? vertex));
  rows.forEach((row) => row.sort((a, b) => firstOrder(a) - firstOrder(b)));
  number();
  const crossings = () => {
    let count = 0;
    for (const row of rows) {
      const segments = row.flatMap((vertex) => vertex.below);
      for (let i = 0; i < segments.length; i += 1) {
        for (let j = i + 1; j < segments.length; j += 1) {
          const a = segments[i];
          const b = segments[j];
          const upper = position.get(a.upper)! - position.get(b.upper)!;
          const lower = position.get(a.lower)! - position.get(b.lower)!;
          if (upper * lower < 0) count += 1;
        }
      }
    }
    return count;
  };
  let best = rows.map((row) => [...row]);
  let fewest = crossings();
  for (let sweep = 0; sweep < SWEEPS && fewest > 0; sweep += 1) {
    const isDown = sweep % 2 === 0;
    const indexes = rows.map((_, index) => index);
    for (const r of isDown ? indexes.slice(1) : indexes.reverse().slice(1)) {
      const weight = (vertex: Vertex) => {
        const joined = (isDown ? vertex.above.map((segment) => segment.upper) : vertex.below.map((segment) => segment.lower)).map((other) => position.get(other)!);
        return joined.length ? joined.reduce((sum, value) => sum + value, 0) / joined.length : position.get(vertex)!;
      };
      const weights = new Map(rows[r].map((vertex) => [vertex, weight(vertex)]));
      rows[r].sort((a, b) => weights.get(a)! - weights.get(b)! || position.get(a)! - position.get(b)!);
      rows[r].forEach((vertex, index) => position.set(vertex, index));
    }
    const count = crossings();
    if (count < fewest) {
      fewest = count;
      best = rows.map((row) => [...row]);
    }
  }
  rows.forEach((row, index) => row.splice(0, row.length, ...best[index]));
}

// Where along its row each card and lane sits: in line with what it is joined to, as near as the gaps between them allow
// (lanes pull harder, so long lines stay straight).
function placeAlong(rows: Vertex[][]): Map<Vertex, number> {
  const centre = new Map<Vertex, number>();
  const gap = (a: Vertex, b: Vertex) => a.half + b.half + (a.id !== null && b.id !== null ? CARD_GAP : LANE_GAP);
  for (const row of rows) {
    let at = 0;
    row.forEach((vertex, index) => {
      if (index) at += gap(row[index - 1], vertex);
      centre.set(vertex, at);
    });
  }
  const settle = (row: Vertex[], wanted: (vertex: Vertex) => number) => {
    const offsets: number[] = [];
    let total = 0;
    row.forEach((vertex, index) => {
      if (index) total += gap(row[index - 1], vertex);
      offsets.push(total);
    });
    const placed = fitInOrder(row.map((vertex, index) => wanted(vertex) - offsets[index]), row.map((vertex) => vertex.weight));
    row.forEach((vertex, index) => centre.set(vertex, placed[index] + offsets[index]));
  };
  const mean = (values: number[], otherwise: number) => (values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : otherwise);
  for (let sweep = 0; sweep < SWEEPS; sweep += 1) {
    const isDown = sweep % 2 === 0;
    const indexes = rows.map((_, index) => index);
    for (const r of isDown ? indexes : indexes.reverse()) {
      settle(rows[r], (vertex) =>
        mean((isDown ? vertex.above.map((segment) => segment.upper) : vertex.below.map((segment) => segment.lower)).map((other) => centre.get(other)!), centre.get(vertex)!),
      );
    }
  }
  for (const row of rows) {
    settle(row, (vertex) => mean([...vertex.above.map((segment) => segment.upper), ...vertex.below.map((segment) => segment.lower)].map((other) => centre.get(other)!), centre.get(vertex)!));
  }
  return centre;
}

// The closest values to those wanted that never go down (pool adjacent violators, weighted).
function fitInOrder(wanted: number[], weights: number[]): number[] {
  const blocks: { value: number; weight: number; count: number }[] = [];
  wanted.forEach((value, index) => {
    blocks.push({ value, weight: weights[index], count: 1 });
    while (blocks.length > 1 && blocks[blocks.length - 2].value > blocks[blocks.length - 1].value) {
      const last = blocks.pop()!;
      const previous = blocks.pop()!;
      const weight = previous.weight + last.weight;
      blocks.push({ value: (previous.value * previous.weight + last.value * last.weight) / weight, weight, count: previous.count + last.count });
    }
  });
  return blocks.flatMap((block) => new Array<number>(block.count).fill(block.value));
}

// Without the points a line runs straight through.
function tidy(points: Point[]): Point[] {
  const kept: Point[] = [];
  for (const point of points) {
    const last = kept[kept.length - 1];
    if (last && Math.abs(last.x - point.x) < 0.01 && Math.abs(last.y - point.y) < 0.01) continue;
    const beforeLast = kept[kept.length - 2];
    if (beforeLast && last && ((Math.abs(beforeLast.x - last.x) < 0.01 && Math.abs(last.x - point.x) < 0.01) || (Math.abs(beforeLast.y - last.y) < 0.01 && Math.abs(last.y - point.y) < 0.01))) {
      kept[kept.length - 1] = point;
      continue;
    }
    kept.push(point);
  }
  return kept;
}
