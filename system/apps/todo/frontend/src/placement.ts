// Where a sticky note may go: every note is the same size and no two ever overlap, the rule mlem keeps (board.py).
// Worked out here too, so a dragged note lands on its free spot at once and the board shows where it will land.

export interface Spot {
  x: number;
  y: number;
}

export interface NoteSize {
  width: number;
  height: number;
  gap: number;
}

export function overlaps(a: Spot, b: Spot, size: NoteSize): boolean {
  return Math.abs(a.x - b.x) < size.width + size.gap && Math.abs(a.y - b.y) < size.height + size.gap;
}

// The spot nearest `wanted` that overlaps none of `others`: `wanted` itself when it is free. The nearest free spot
// is `wanted` moved across to just beside a note, up or down to just above or below one, or both.
export function nearestFreeSpot(wanted: Spot, others: Spot[], size: NoteSize): Spot {
  const isFree = (spot: Spot) => !others.some((other) => overlaps(spot, other, size));
  if (isFree(wanted)) return wanted;
  const stepX = size.width + size.gap;
  const stepY = size.height + size.gap;
  const xs = new Set([wanted.x, ...others.flatMap((other) => [other.x - stepX, other.x + stepX])]);
  const ys = new Set([wanted.y, ...others.flatMap((other) => [other.y - stepY, other.y + stepY])]);
  const spots: (Spot & { distance: number })[] = [];
  for (const x of xs) for (const y of ys) spots.push({ x, y, distance: (x - wanted.x) ** 2 + (y - wanted.y) ** 2 });
  spots.sort((a, b) => a.distance - b.distance || a.y - b.y || a.x - b.x);
  const found = spots.find(isFree);
  return found ? { x: found.x, y: found.y } : wanted;
}
