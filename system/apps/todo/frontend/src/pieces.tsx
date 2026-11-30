// Pieces on the whiteboard: each part of what is drawn there (a screen, a diagram, a flow, anything) is a piece. A
// piece is tldraw's frame as it comes: an edge, its name above it, and the size it was drawn at (a wireframe's screen
// keeps its edge and its size). Drawing inside a piece, or dragging something onto it, puts it in the piece. Each piece
// can be hidden on this device: hiding one hides everything in it. A concept (groups.tsx) can be hidden the same way,
// and a piece folded in the Pieces list (its concepts left out of the list, not off the board).
import { Atom, Box, Editor, FrameShapeUtil, TLFrameShape, TLShape, TLShapeId, atom, createShapeId } from "tldraw";
import { NOTE_SHAPE_TYPE, isNoteShape } from "./noteShape";

// Room left around the shapes a new piece is made of, in board units.
export const PIECE_PADDING = 32;

const NAMES_KEY = "mlem-piece-names-shown";

function readNamesShown(): boolean {
  try {
    return localStorage.getItem(NAMES_KEY) === "1";
  } catch {
    return false;
  }
}

// Whether every concept's name shows on the board, not only the one under the pointer (on this device, for every
// board).
export const namesShown = atom("are the names shown", readNamesShown());

export function setNamesShown(isShown: boolean) {
  namesShown.set(isShown);
  try {
    localStorage.setItem(NAMES_KEY, isShown ? "1" : "0");
  } catch {
    // Not kept for next time; shown or hidden for now all the same.
  }
}

export function isPiece(shape: TLShape | undefined): shape is TLFrameShape {
  return shape?.type === "frame";
}

export interface BoardPiece {
  id: TLShapeId;
  name: string;
}

// Every piece on the board's page, in reading order (top to bottom, then left to right).
export function piecesOf(editor: Editor): BoardPiece[] {
  return editor
    .getCurrentPageShapes()
    .filter(isPiece)
    .map((shape) => ({ shape, bounds: editor.getShapePageBounds(shape.id) }))
    .sort((a, b) => (a.bounds?.y ?? 0) - (b.bounds?.y ?? 0) || (a.bounds?.x ?? 0) - (b.bounds?.x ?? 0))
    .map(({ shape }) => ({ id: shape.id, name: shape.props.name.trim() || "Untitled" }));
}

// The piece a shape is in (the innermost), or null for one on the board itself.
export function pieceOf(editor: Editor, shape: TLShape): TLFrameShape | null {
  return (editor.findShapeAncestor(shape, (ancestor) => isPiece(ancestor)) as TLFrameShape | undefined) ?? null;
}

// "Piece 1", "Piece 2", ... the first such name no piece on the board has yet.
export function nextPieceName(editor: Editor): string {
  const taken = new Set(piecesOf(editor).map((piece) => piece.name.toLowerCase()));
  let number = 1;
  while (taken.has(`piece ${number}`)) number += 1;
  return `Piece ${number}`;
}

// -- hiding pieces and concepts ---------------------------------------------------------------------------------------

const hiddenByEditor = new WeakMap<Editor, Atom<ReadonlySet<TLShapeId>>>();
const hiddenKeys = new WeakMap<Editor, string>();

function hiddenAtom(editor: Editor): Atom<ReadonlySet<TLShapeId>> {
  let found = hiddenByEditor.get(editor);
  if (!found) {
    found = atom<ReadonlySet<TLShapeId>>("the hidden pieces", new Set());
    hiddenByEditor.set(editor, found);
  }
  return found;
}

// The pieces and concepts hidden on this device.
export function hiddenPieces(editor: Editor): ReadonlySet<TLShapeId> {
  return hiddenAtom(editor).get();
}

export function setHiddenPieces(editor: Editor, ids: Iterable<TLShapeId>) {
  const next = new Set(ids);
  hiddenAtom(editor).set(next);
  const key = hiddenKeys.get(editor);
  if (!key) return;
  try {
    localStorage.setItem(key, JSON.stringify([...next]));
  } catch {
    // Hidden for now, not kept for next time.
  }
}

// Hide or show one piece or concept (what is in it goes with it).
export function setPieceHidden(editor: Editor, id: TLShapeId, isHidden: boolean) {
  const next = new Set(hiddenPieces(editor));
  if (isHidden) next.add(id);
  else next.delete(id);
  if (isHidden && editor.getSelectedShapeIds().some((selected) => selected === id || editor.hasAncestor(selected, id))) {
    editor.selectNone();
  }
  setHiddenPieces(editor, next);
}

// Show these shapes if a hidden piece or concept hides them (they, or what they are in, shown again).
export function unhideShapes(editor: Editor, ids: TLShapeId[]) {
  const hidden = hiddenPieces(editor);
  if (!hidden.size) return;
  const hiding = new Set<TLShapeId>();
  for (const id of ids) {
    if (!editor.getShape(id)) continue;
    for (const each of [id, ...editor.getShapeAncestors(id).map((ancestor) => ancestor.id)]) {
      if (hidden.has(each)) hiding.add(each);
    }
  }
  if (hiding.size) setHiddenPieces(editor, [...hidden].filter((id) => !hiding.has(id)));
}

// For tldraw's getShapeVisibility: a hidden piece or concept is hidden, and what is in it with it.
export function pieceVisibility(shape: TLShape, editor: Editor): "hidden" | "inherit" {
  return hiddenAtom(editor).get().has(shape.id) ? "hidden" : "inherit";
}

// -- folding pieces in the Pieces list ---------------------------------------------------------------------------------

// What a folded entry is: a piece's id, or LOOSE for the concepts on the board itself.
export const LOOSE = "loose";
export type FoldId = TLShapeId | typeof LOOSE;

const foldedByEditor = new WeakMap<Editor, Atom<ReadonlySet<FoldId>>>();
const foldedKeys = new WeakMap<Editor, string>();

function foldedAtom(editor: Editor): Atom<ReadonlySet<FoldId>> {
  let found = foldedByEditor.get(editor);
  if (!found) {
    found = atom<ReadonlySet<FoldId>>("the folded pieces", new Set());
    foldedByEditor.set(editor, found);
  }
  return found;
}

// The pieces folded in the Pieces list on this device.
export function foldedPieces(editor: Editor): ReadonlySet<FoldId> {
  return foldedAtom(editor).get();
}

export function setPieceFolded(editor: Editor, id: FoldId, isFolded: boolean) {
  const next = new Set(foldedPieces(editor));
  if (isFolded) next.add(id);
  else next.delete(id);
  foldedAtom(editor).set(next);
  const key = foldedKeys.get(editor);
  if (!key) return;
  try {
    localStorage.setItem(key, JSON.stringify([...next]));
  } catch {
    // Folded for now, not kept for next time.
  }
}

// -- the piece itself ------------------------------------------------------------------------------------------------

// tldraw's frame, as a piece.
export class PieceShapeUtil extends FrameShapeUtil {
  // Sticky notes are mlem's and stay on the board itself.
  override canReceiveNewChildrenOfType(shape: TLFrameShape, type: TLShape["type"]) {
    return type !== NOTE_SHAPE_TYPE && super.canReceiveNewChildrenOfType(shape, type);
  }
}

// -- making pieces ---------------------------------------------------------------------------------------------------

// Put shapes in a new piece of their own, named "Piece N" (sticky notes and pieces are left out). Gives its id.
export function makePiece(editor: Editor, shapeIds: TLShapeId[]): TLShapeId {
  const shapes = shapeIds
    .map((id) => editor.getShape(id))
    .filter((shape): shape is TLShape => shape !== undefined && !isNoteShape(shape) && !isPiece(shape));
  if (!shapes.length) throw new Error("Select drawn shapes or text to make a piece of.");
  const boxes = shapes.map((shape) => editor.getShapePageBounds(shape.id)).filter((box): box is Box => box !== undefined);
  const content = Box.Common(boxes);
  const id = createShapeId();
  editor.markHistoryStoppingPoint("make a piece");
  editor.run(() => {
    editor.createShape<TLFrameShape>({
      id,
      type: "frame",
      parentId: editor.getCurrentPageId(),
      x: content.minX - PIECE_PADDING,
      y: content.minY - PIECE_PADDING,
      props: { w: content.w + PIECE_PADDING * 2, h: content.h + PIECE_PADDING * 2, name: nextPieceName(editor) },
    });
    editor.reparentShapes(
      shapes.map((shape) => shape.id),
      id,
    );
    editor.select(id);
  });
  return id;
}

// Bring the board to a piece (shown again if hidden) and select it.
export function showPiece(editor: Editor, id: TLShapeId) {
  if (hiddenPieces(editor).has(id)) setPieceHidden(editor, id, false);
  const bounds = editor.getShapePageBounds(id);
  if (!bounds) return;
  editor.select(id);
  editor.zoomToBounds(bounds, { targetZoom: Math.min(1, editor.getZoomLevel() * 2), inset: 96, animation: { duration: 280 } });
}

// The ids kept under a key on this device; none when unreadable (every piece shows, unfolded).
function readIds(key: string): string[] {
  try {
    const saved = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(saved) ? saved.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

// Set pieces going on a mounted board: the hidden and folded ones read back for it (under storageKey), and every new
// piece named.
// Gives the function that stops it.
export function startPieces(editor: Editor, storageKey: string): () => void {
  const key = `${storageKey}-hidden-pieces`;
  hiddenKeys.set(editor, key);
  hiddenAtom(editor).set(new Set(readIds(key) as TLShapeId[]));
  const foldKey = `${storageKey}-folded-pieces`;
  foldedKeys.set(editor, foldKey);
  foldedAtom(editor).set(new Set(readIds(foldKey) as FoldId[]));
  // A piece drawn without a name is called "Piece N" (the next number not taken), which the owner can rename.
  const stopNaming = editor.sideEffects.registerBeforeCreateHandler("shape", (shape, source) => {
    if (source !== "user" || !isPiece(shape) || shape.props.name) return shape;
    return { ...shape, props: { ...shape.props, name: nextPieceName(editor) } };
  });
  return stopNaming;
}
