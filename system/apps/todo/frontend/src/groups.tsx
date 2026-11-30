// Concepts on the whiteboard: shapes put together under a name ("Concept A") with a short note, so the owner (and an
// agent in a conversation about the board) can talk about them by name. A concept sits in a piece (pieces.tsx), or on
// the board itself ("loose"). It is tldraw's own group of the shapes, so they move and select as one; its name and note
// live in the group's meta (`mlemGroup`, its name from when concepts were called groups) and are saved with the drawing.
// One shape can carry a name and note of its own without being grouped. Sticky notes and pieces are never concepts.
//
// The names and notes are a layer over the board, drawn in screen pixels: nothing outlines a concept, its name shows on
// a small label above it while the pointer is over it, and its note opens on the label. The Pieces button at the top of
// the board lists every piece with its concepts under it, and finds them by name or note: a click brings the board to
// one, the arrow folds a piece's concepts away in the list, an eye hides or shows a piece or a concept on this device,
// Only shows a piece alone, the link button copies a link to one, and on a page framing the board (etch's), the plus
// puts one in that page's message. The pointer on a row of the list picks out that piece or concept on the board.
import { KeyboardEvent, SyntheticEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Atom, Editor, TLShape, TLShapeId, atom, createShapeId, useEditor, useValue } from "tldraw";
import { boardHooksIfMounted } from "./hooks";
import { isNoteShape } from "./noteShape";
import {
  FoldId,
  LOOSE,
  foldedPieces,
  hiddenPieces,
  isPiece,
  namesShown,
  pieceOf,
  piecesOf,
  setHiddenPieces,
  setNamesShown,
  setPieceFolded,
  setPieceHidden,
  showPiece,
  unhideShapes,
} from "./pieces";

export const GROUP_META = "mlemGroup";

export interface GroupMeta {
  name: string;
  note: string;
  // Whether mlem grouped the shapes for it (taking its name off then ungroups them), or it is one shape's own.
  made: boolean;
}

export interface BoardGroup {
  id: TLShapeId;
  name: string;
  note: string;
  // The shapes in it: the group's children, or the one shape itself.
  shapeIds: TLShapeId[];
  // The piece it is in, or null for a loose one.
  pieceId: TLShapeId | null;
}

// What the group box is doing: naming a new group from shapes, or changing one.
type Editing = { kind: "new"; shapeIds: TLShapeId[] } | { kind: "edit"; id: TLShapeId } | null;

const BOX_WIDTH = 280;
const GAP = 12;
const OUTLINE_PAD = 8;
// Room the name label takes above a concept, in screen pixels: the pointer there still counts as over it.
const TAG_ROOM = 26;
const MAX_NAME = 60;
const MAX_NOTE = 1000;

const editings = new WeakMap<Editor, Atom<Editing>>();
const pointedAts = new WeakMap<Editor, Atom<TLShapeId | null>>();

// The piece or concept whose row in the Pieces list is under the pointer: it is picked out on the board.
function pointedAtOf(editor: Editor): Atom<TLShapeId | null> {
  let found = pointedAts.get(editor);
  if (!found) {
    found = atom<TLShapeId | null>("the piece or concept pointed at in the list", null);
    pointedAts.set(editor, found);
  }
  return found;
}

function editingOf(editor: Editor): Atom<Editing> {
  let found = editings.get(editor);
  if (!found) {
    found = atom<Editing>("the group being named", null);
    editings.set(editor, found);
  }
  return found;
}

export function isNamingGroup(editor: Editor): boolean {
  return editingOf(editor).get() !== null;
}

export function startGrouping(editor: Editor, shapeIds: TLShapeId[]) {
  const only = shapeIds.length === 1 ? editor.getShape(shapeIds[0]) : undefined;
  editingOf(editor).set(only && groupMetaOf(only) ? { kind: "edit", id: only.id } : { kind: "new", shapeIds });
}

export function startEditingGroup(editor: Editor, id: TLShapeId) {
  editingOf(editor).set({ kind: "edit", id });
}

function stopEditing(editor: Editor) {
  editingOf(editor).set(null);
  editor.focus();
}

export function groupMetaOf(shape: TLShape): GroupMeta | null {
  if (isPiece(shape)) return null;
  const meta = (shape.meta as Record<string, unknown> | undefined)?.[GROUP_META] as Partial<GroupMeta> | undefined;
  if (!meta || typeof meta !== "object" || typeof meta.name !== "string" || !meta.name.trim()) return null;
  return { name: meta.name, note: typeof meta.note === "string" ? meta.note : "", made: meta.made === true };
}

// Every concept on the board's page, in reading order.
export function groupsOf(editor: Editor): BoardGroup[] {
  const found: (BoardGroup & { x: number; y: number })[] = [];
  for (const shape of editor.getCurrentPageShapes()) {
    const meta = groupMetaOf(shape);
    if (!meta) continue;
    const shapeIds = shape.type === "group" ? editor.getSortedChildIdsForParent(shape.id) : [shape.id];
    const bounds = editor.getShapePageBounds(shape.id);
    const pieceId = pieceOf(editor, shape)?.id ?? null;
    found.push({ id: shape.id, name: meta.name, note: meta.note, shapeIds, pieceId, x: bounds?.x ?? 0, y: bounds?.y ?? 0 });
  }
  found.sort((a, b) => a.y - b.y || a.x - b.x);
  return found.map(({ id, name, note, shapeIds, pieceId }) => ({ id, name, note, shapeIds, pieceId }));
}

// "Concept A", "Concept B", ... the first such name no concept on the board has yet.
export function nextGroupName(editor: Editor): string {
  const taken = new Set(groupsOf(editor).map((group) => group.name.trim().toLowerCase()));
  for (let n = 0; n < 702; n++) {
    const letters = n < 26 ? String.fromCharCode(65 + n) : String.fromCharCode(64 + Math.floor(n / 26)) + String.fromCharCode(65 + (n % 26));
    const name = `Concept ${letters}`;
    if (!taken.has(name.toLowerCase())) return name;
  }
  return `Concept ${taken.size + 1}`;
}

function setMeta(editor: Editor, shape: TLShape, meta: GroupMeta | null) {
  const rest = { ...(shape.meta as Record<string, unknown>) };
  if (meta) rest[GROUP_META] = { ...meta };
  else delete rest[GROUP_META];
  editor.updateShape({ id: shape.id, type: shape.type, meta: rest as TLShape["meta"] });
}

// Put shapes together under a name and note: several become one tldraw group; one keeps them itself. Sticky notes are
// left out (they are mlem's and stay on the board itself). Gives the group's id.
export function makeGroup(editor: Editor, shapeIds: TLShapeId[], name: string, note: string): TLShapeId {
  const shapes = shapeIds
    .map((id) => editor.getShape(id))
    .filter((shape): shape is TLShape => shape !== undefined && !isNoteShape(shape) && !isPiece(shape));
  if (!shapes.length) throw new Error("Select drawn shapes or text to make a concept of.");
  editor.markHistoryStoppingPoint("make a concept");
  if (shapes.length === 1) {
    setMeta(editor, shapes[0], { name, note, made: false });
    return shapes[0].id;
  }
  const groupId = createShapeId();
  editor.run(() => {
    editor.groupShapes(
      shapes.map((shape) => shape.id),
      { groupId, select: true },
    );
    const group = editor.getShape(groupId);
    if (!group) throw new Error("Those shapes couldn't be put together.");
    setMeta(editor, group, { name, note, made: true });
  });
  return groupId;
}

export function changeGroup(editor: Editor, id: TLShapeId, name: string, note: string) {
  const shape = editor.getShape(id);
  const meta = shape ? groupMetaOf(shape) : null;
  if (!shape || !meta) return;
  editor.markHistoryStoppingPoint("change a concept");
  setMeta(editor, shape, { ...meta, name, note });
}

// Take a group's name and note off; shapes mlem grouped for it are ungrouped again.
export function removeGroup(editor: Editor, id: TLShapeId) {
  const shape = editor.getShape(id);
  const meta = shape ? groupMetaOf(shape) : null;
  if (!shape || !meta) return;
  editor.markHistoryStoppingPoint("remove a concept");
  editor.run(() => {
    setMeta(editor, shape, null);
    if (meta.made && shape.type === "group") editor.ungroupShapes([id], { select: false });
  });
}

// Bring the board to a group (shown again if hidden, or in a hidden piece) and select it.
export function showGroup(editor: Editor, id: TLShapeId) {
  unhideShapes(editor, [id]);
  const bounds = editor.getShapePageBounds(id);
  if (!bounds) return;
  editor.select(id);
  editor.zoomToBounds(bounds, { targetZoom: Math.min(1, editor.getZoomLevel() * 2), inset: 96, animation: { duration: 280 } });
}

function keepFromBoard(event: SyntheticEvent) {
  event.stopPropagation();
}

// -- the layer: a name label for each concept, no box around it ------------------------------------------------------

// The named groups selected, or holding a selected shape.
function selectedGroups(editor: Editor): TLShapeId[] {
  const selected = editor.getSelectedShapeIds();
  if (!selected.length) return [];
  return groupsOf(editor)
    .filter((group) => selected.some((id) => id === group.id || editor.hasAncestor(id, group.id)))
    .map((group) => group.id);
}

function GroupOutlines() {
  const editor = useEditor();
  // The concept whose name label is under the pointer: its label stays, and its note opens above it.
  const [held, setHeld] = useState<TLShapeId | null>(null);
  // A concept is a name for some of what is drawn, not a thing drawn: no box goes round it. At rest none shows. Its
  // name shows above it while the pointer is over it (the innermost, when concepts lie inside one another), while it
  // is selected or holds a selected shape, and for all with Show names. Its note opens only with the pointer on the
  // name, so it never covers the drawing while the pointer is just passing over.
  const openIds = useValue(
    "which groups show their names and notes",
    () => {
      const open = new Set(selectedGroups(editor));
      if (namesShown.get()) groupsOf(editor).forEach((group) => open.add(group.id));
      const pointedAt = pointedAtOf(editor).get();
      if (pointedAt) open.add(pointedAt);
      if (editor.getInstanceState().isHoveringCanvas) {
        const point = editor.inputs.getCurrentPagePoint();
        const zoom = editor.getZoomLevel();
        // The pointer on a concept itself wins over the pointer in the room above one, where its label sits (which
        // is often on the concept above it); among either, the smallest (the innermost) wins.
        let innermost: { id: TLShapeId; area: number; isOn: boolean } | null = null;
        for (const group of groupsOf(editor)) {
          const bounds = editor.getShapePageBounds(group.id);
          if (!bounds || editor.isShapeHidden(group.id)) continue;
          const side = OUTLINE_PAD / zoom;
          const isAcross = point.x >= bounds.minX - side && point.x <= bounds.maxX + side;
          const isOn = isAcross && point.y >= bounds.minY - side && point.y <= bounds.maxY + side;
          const isOver = isAcross && point.y >= bounds.minY - (OUTLINE_PAD + TAG_ROOM) / zoom && point.y <= bounds.maxY + side;
          if (!isOver) continue;
          const area = bounds.w * bounds.h;
          const isBetter = !innermost || (isOn && !innermost.isOn) || (isOn === innermost.isOn && area < innermost.area);
          if (isBetter) innermost = { id: group.id, area, isOn };
        }
        if (innermost) open.add(innermost.id);
      }
      return [...open].sort().join(" ");
    },
    [editor],
  );
  const isOpen = (id: TLShapeId) => held === id || openIds.split(" ").includes(id);
  const placed = useValue(
    "where each group's outline sits",
    () => {
      editor.getCamera();
      return groupsOf(editor).flatMap((group) => {
        const bounds = editor.getShapePageBounds(group.id);
        if (!bounds || editor.isShapeHidden(group.id)) return [];
        const topLeft = editor.pageToViewport({ x: bounds.minX, y: bounds.minY });
        const bottomRight = editor.pageToViewport({ x: bounds.maxX, y: bounds.maxY });
        return [{ ...group, x: topLeft.x - OUTLINE_PAD, y: topLeft.y - OUTLINE_PAD, w: bottomRight.x - topLeft.x + OUTLINE_PAD * 2, h: bottomRight.y - topLeft.y + OUTLINE_PAD * 2 }];
      });
    },
    [editor],
  );
  return (
    <>
      {placed.map((group) => (
        <div
          key={group.id}
          className="mlem-group-outline"
          data-group-id={group.id}
          data-open={isOpen(group.id) ? "" : undefined}
          style={{ left: group.x, top: group.y, width: group.w, height: group.h }}
        >
          {isOpen(group.id) ? (
            <div className="mlem-group-label" onPointerEnter={() => setHeld(group.id)} onPointerLeave={() => setHeld(null)}>
              {group.note && held === group.id ? (
                <button
                  type="button"
                  className="mlem-group-note"
                  title="Click to edit"
                  onPointerDown={keepFromBoard}
                  onClick={() => startEditingGroup(editor, group.id)}
                >
                  {group.note}
                </button>
              ) : null}
              <button
                type="button"
                className={`mlem-group-tag${group.note ? " has-note" : ""}`}
                title={`${group.name}: click to select, double-click to edit`}
                onPointerDown={keepFromBoard}
                onClick={() => editor.select(group.id)}
                onDoubleClick={() => startEditingGroup(editor, group.id)}
              >
                {group.name}
              </button>
            </div>
          ) : null}
        </div>
      ))}
    </>
  );
}

// -- the piece or concept pointed at in the Pieces list, picked out on the board ----------------------------------------

// A tinted box with an edge over it (round a concept with the room its label keeps; on a piece's own edge), dashed for
// one hidden on this device, so it shows where that is.
function PointedAt() {
  const editor = useEditor();
  const box = useValue(
    "where the piece or concept pointed at in the list is",
    () => {
      const id = pointedAtOf(editor).get();
      editor.getCamera();
      const shape = id ? editor.getShape(id) : undefined;
      const bounds = shape ? editor.getShapePageBounds(shape.id) : undefined;
      if (!shape || !bounds) return null;
      const pad = isPiece(shape) ? 2 : OUTLINE_PAD;
      const topLeft = editor.pageToViewport({ x: bounds.minX, y: bounds.minY });
      const bottomRight = editor.pageToViewport({ x: bounds.maxX, y: bounds.maxY });
      const isHidden = editor.isShapeHidden(shape.id);
      return { x: topLeft.x - pad, y: topLeft.y - pad, w: bottomRight.x - topLeft.x + pad * 2, h: bottomRight.y - topLeft.y + pad * 2, isHidden };
    },
    [editor],
  );
  if (!box) return null;
  return (
    <div
      className="mlem-pointed-at"
      data-hidden={box.isHidden ? "" : undefined}
      style={{ left: box.x, top: box.y, width: box.w, height: box.h }}
    />
  );
}

// -- the Pieces button: every piece with its concepts under it, each a click away, each hidden or shown, found by name --

const EYE = "M12 5c5 0 9 4.5 10 7-1 2.5-5 7-10 7S3 14.5 2 12c1-2.5 5-7 10-7zm0 3a4 4 0 100 8 4 4 0 000-8zm0 2a2 2 0 110 4 2 2 0 010-4z";
const EYE_OFF =
  "M3.3 2 22 20.7 20.7 22l-3.4-3.4A11 11 0 0112 19c-5 0-9-4.5-10-7 .6-1.5 2.2-3.8 4.6-5.4L2 3.3 3.3 2zM12 5c5 0 9 4.5 10 7-.5 1.2-1.6 2.9-3.2 4.3l-3-3A4 4 0 0010.7 8.2L8.6 6.1C9.6 5.4 10.8 5 12 5z";
// Drawn as strokes (the plus, the link, the tick after a copy, the fold arrow, the magnifier).
const PLUS = "M12 5v14M5 12h14";
const LINK = "M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71";
const TICK = "M5 12.5l4.5 4.5L19 7.5";
const CHEVRON = "M9 6l6 6-6 6";
const MAGNIFIER = "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4";

function StrokeIcon({ path }: { path: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={path} />
    </svg>
  );
}

type Thing = { id: TLShapeId; name: string; kind: "piece" | "concept" };

function PiecesButton() {
  const editor = useEditor();
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState("");
  // The piece or concept whose link was just copied: its link button shows a tick for a moment.
  const [copied, setCopied] = useState<TLShapeId | null>(null);
  const pieces = useValue("the board's pieces", () => piecesOf(editor), [editor]);
  const groups = useValue("the board's concepts", () => groupsOf(editor), [editor]);
  const hidden = useValue("the hidden pieces", () => hiddenPieces(editor), [editor]);
  const folded = useValue("the folded pieces", () => foldedPieces(editor), [editor]);
  const isNamed = useValue("are the names shown", () => namesShown.get(), []);
  // Only on a page that frames the board (etch's), whose message a piece or concept can go into.
  const hooks = boardHooksIfMounted(editor);
  const mention = hooks?.mention;
  // Only where a link can open the board on it (a project's board, not a task's own).
  const copyLink = hooks?.copyLink;
  const hiddenCount = hidden.size;
  const loose = groups.filter((group) => group.pieceId === null);

  const words = query.trim().toLowerCase();
  const isSearching = words.length > 0;
  const matches = (text: string) => text.toLowerCase().includes(words);
  const conceptMatches = (group: BoardGroup) => matches(group.name) || matches(group.note);
  // The concepts listed under a piece (or under Loose): every one while it is unfolded, none while it is folded. While
  // searching, the ones found are listed whatever the fold, and a piece found by its own name lists as usual.
  const listed = (foldId: FoldId, concepts: BoardGroup[], isFound: boolean) => {
    if (isSearching && !(isFound && !folded.has(foldId))) return concepts.filter(conceptMatches);
    return folded.has(foldId) ? [] : concepts;
  };

  const close = () => {
    setIsOpen(false);
    setQuery("");
    pointedAtOf(editor).set(null);
  };
  // Nothing stays picked out once the list is gone.
  useEffect(
    () => () => {
      pointedAtOf(editor).set(null);
    },
    [editor],
  );
  const pointAt = (id: TLShapeId) => ({
    onPointerEnter: () => pointedAtOf(editor).set(id),
    onPointerLeave: () => {
      if (pointedAtOf(editor).get() === id) pointedAtOf(editor).set(null);
    },
  });

  const linkButton = (thing: Thing) =>
    copyLink ? (
      <button
        type="button"
        className="mlem-pieces-icon mlem-pieces-link"
        data-copied={copied === thing.id ? "" : undefined}
        title={copied === thing.id ? "Link copied" : "Copy a link to it"}
        aria-label={`Copy a link to ${thing.name}`}
        onClick={() => {
          copyLink(thing);
          setCopied(thing.id);
          window.setTimeout(() => setCopied((now) => (now === thing.id ? null : now)), 1600);
        }}
      >
        <StrokeIcon path={copied === thing.id ? TICK : LINK} />
      </button>
    ) : null;

  const mentionButton = (thing: Thing) =>
    mention ? (
      <button
        type="button"
        className="mlem-pieces-icon mlem-pieces-mention"
        title="Add to chat"
        aria-label={`Add ${thing.name} to the chat`}
        onClick={() => mention(thing)}
      >
        <StrokeIcon path={PLUS} />
      </button>
    ) : null;

  const eyeButton = (id: TLShapeId, name: string) => {
    const isHidden = hidden.has(id);
    return (
      <button
        type="button"
        className="mlem-pieces-eye"
        aria-pressed={!isHidden}
        title={isHidden ? "Show" : "Hide"}
        aria-label={`${isHidden ? "Show" : "Hide"} ${name}`}
        onClick={() => setPieceHidden(editor, id, !isHidden)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d={isHidden ? EYE_OFF : EYE} />
        </svg>
      </button>
    );
  };

  const foldButton = (foldId: FoldId, name: string, count: number) => {
    const isFolded = folded.has(foldId);
    return (
      <button
        type="button"
        className="mlem-pieces-fold"
        aria-expanded={!isFolded}
        disabled={!count}
        title={count ? (isFolded ? "Unfold" : "Fold") : undefined}
        aria-label={`${isFolded ? "Unfold" : "Fold"} ${name}`}
        onClick={() => setPieceFolded(editor, foldId, !isFolded)}
      >
        {count ? <StrokeIcon path={CHEVRON} /> : null}
      </button>
    );
  };

  const conceptRow = (group: BoardGroup) => {
    const thing: Thing = { id: group.id, name: group.name, kind: "concept" };
    return (
      <li key={group.id} className="mlem-pieces-concept" data-hidden={hidden.has(group.id) ? "" : undefined} {...pointAt(group.id)}>
        {eyeButton(group.id, group.name)}
        <button type="button" className="mlem-groups-item" onClick={() => showGroup(editor, group.id)}>
          <span className="mlem-groups-name">{group.name}</span>
          {group.note ? <span className="mlem-groups-item-note">{group.note}</span> : null}
        </button>
        {mentionButton(thing)}
        {linkButton(thing)}
        <button
          type="button"
          className="mlem-groups-edit"
          onClick={() => {
            close();
            startEditingGroup(editor, group.id);
          }}
        >
          Edit
        </button>
      </li>
    );
  };

  const shownPieces = pieces.flatMap((piece) => {
    const concepts = groups.filter((group) => group.pieceId === piece.id);
    const isFound = !isSearching || matches(piece.name);
    const under = listed(piece.id, concepts, isFound);
    return isFound || under.length ? [{ piece, concepts, under }] : [];
  });
  const looseUnder = listed(LOOSE, loose, false);
  const isLooseShown = loose.length > 0 && (!isSearching || looseUnder.length > 0);
  const hasAny = pieces.length > 0 || loose.length > 0;

  return (
    <div className="mlem-groups" onPointerDown={keepFromBoard} onWheel={keepFromBoard}>
      <button
        type="button"
        className="mlem-groups-button"
        aria-expanded={isOpen}
        data-hidden-layer={hiddenCount ? "" : undefined}
        title={hiddenCount ? `Pieces (${hiddenCount} hidden)` : "Pieces"}
        onClick={() => (isOpen ? close() : setIsOpen(true))}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M3 3h8v8H3V3zm2 2v4h4V5H5zm8-2h8v8h-8V3zm2 2v4h4V5h-4zM3 13h8v8H3v-8zm2 2v4h4v-4H5zm8-2h8v8h-8v-8z" />
        </svg>
        Pieces{pieces.length ? <span className="mlem-groups-count">{pieces.length}</span> : null}
      </button>
      {isOpen ? (
        <div className="mlem-groups-panel" role="dialog" aria-label="Pieces">
          {hasAny ? (
            <label className="mlem-pieces-search">
              <StrokeIcon path={MAGNIFIER} />
              <input
                type="search"
                value={query}
                placeholder="Find a piece or concept"
                aria-label="Find a piece or concept"
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  event.stopPropagation();
                  if (event.key === "Escape") {
                    event.preventDefault();
                    if (query) setQuery("");
                    else close();
                  }
                }}
                onKeyUp={keepFromBoard}
              />
            </label>
          ) : null}
          <div className="mlem-pieces-head">
            <label className="mlem-groups-shown">
              <input type="checkbox" checked={isNamed} onChange={(event) => setNamesShown(event.target.checked)} />
              Show names
            </label>
            {hiddenCount ? (
              <button type="button" className="mlem-groups-edit" onClick={() => setHiddenPieces(editor, [])}>
                Show all
              </button>
            ) : null}
          </div>
          {!hasAny ? (
            <div className="mlem-groups-empty">No pieces yet. Select shapes and press Make a piece.</div>
          ) : shownPieces.length || isLooseShown ? (
            <ul className="mlem-groups-list">
              {shownPieces.map(({ piece, concepts, under }) => {
                const isHidden = hidden.has(piece.id);
                const thing: Thing = { id: piece.id, name: piece.name, kind: "piece" };
                return (
                  <li key={piece.id} className="mlem-pieces-piece" data-hidden={isHidden ? "" : undefined}>
                    <div className="mlem-pieces-row" {...pointAt(piece.id)}>
                      {foldButton(piece.id, piece.name, concepts.length)}
                      {eyeButton(piece.id, piece.name)}
                      <button type="button" className="mlem-groups-item" onClick={() => showPiece(editor, piece.id)}>
                        <span className="mlem-groups-name">
                          {piece.name}
                          {folded.has(piece.id) && concepts.length ? <span className="mlem-pieces-folded-count">{concepts.length}</span> : null}
                        </span>
                      </button>
                      <button
                        type="button"
                        className="mlem-groups-edit"
                        title="Hide the other pieces"
                        onClick={() => {
                          const pieceIds = new Set(pieces.map((other) => other.id));
                          // The other pieces hidden, this one shown; concepts keep however they were.
                          const kept = [...hidden].filter((id) => !pieceIds.has(id));
                          setHiddenPieces(editor, [...kept, ...pieces.filter((other) => other.id !== piece.id).map((other) => other.id)]);
                        }}
                      >
                        Only
                      </button>
                      {mentionButton(thing)}
                      {linkButton(thing)}
                    </div>
                    {under.length ? <ul className="mlem-pieces-concepts">{under.map(conceptRow)}</ul> : null}
                  </li>
                );
              })}
              {isLooseShown ? (
                <li className="mlem-pieces-piece">
                  <div className="mlem-pieces-row mlem-pieces-loose-row">
                    {foldButton(LOOSE, "Loose", loose.length)}
                    <div className="mlem-pieces-loose">
                      Loose
                      {folded.has(LOOSE) ? <span className="mlem-pieces-folded-count">{loose.length}</span> : null}
                    </div>
                  </div>
                  {looseUnder.length ? <ul className="mlem-pieces-concepts">{looseUnder.map(conceptRow)}</ul> : null}
                </li>
              ) : null}
            </ul>
          ) : (
            <div className="mlem-groups-empty">Nothing called that.</div>
          )}
        </div>
      ) : null}
    </div>
  );
}

// -- the box a concept is named in -------------------------------------------------------------------------------------

function GroupBox() {
  const editor = useEditor();
  const editing = useValue("the group being named", () => editingOf(editor).get(), [editor]);
  if (!editing) return null;
  const key = editing.kind === "new" ? `new:${editing.shapeIds.join(",")}` : `edit:${editing.id}`;
  return <GroupForm key={key} editor={editor} editing={editing} />;
}

function GroupForm({ editor, editing }: { editor: Editor; editing: NonNullable<Editing> }) {
  const existing = editing.kind === "edit" ? editor.getShape(editing.id) : undefined;
  const meta = existing ? groupMetaOf(existing) : null;
  const [name, setName] = useState(() => meta?.name ?? nextGroupName(editor));
  const [note, setNote] = useState(() => meta?.note ?? "");
  const [problem, setProblem] = useState("");
  const nameRef = useRef<HTMLInputElement>(null);
  const shapeIds = editing.kind === "new" ? editing.shapeIds : [editing.id];
  const spot = useValue(
    "where the group box sits",
    () => {
      const boxes = shapeIds.map((id) => editor.getShapePageBounds(id)).filter((box) => box !== undefined);
      const viewport = editor.getViewportScreenBounds();
      if (!boxes.length) return { x: viewport.w / 2, y: 80 };
      const minX = Math.min(...boxes.map((b) => b!.minX));
      const maxX = Math.max(...boxes.map((b) => b!.maxX));
      const minY = Math.min(...boxes.map((b) => b!.minY));
      const maxY = Math.max(...boxes.map((b) => b!.maxY));
      const below = editor.pageToViewport({ x: (minX + maxX) / 2, y: maxY });
      const above = editor.pageToViewport({ x: (minX + maxX) / 2, y: minY });
      const x = Math.min(Math.max(below.x, BOX_WIDTH / 2 + 8), viewport.w - BOX_WIDTH / 2 - 8);
      if (below.y + 230 < viewport.h) return { x, y: Math.max(below.y + GAP + OUTLINE_PAD, 8) };
      if (above.y - 230 > 0) return { x, y: above.y - GAP - 220 };
      return { x, y: 8 };
    },
    [editor, shapeIds.join(",")],
  );

  useLayoutEffect(() => {
    nameRef.current?.focus();
    nameRef.current?.select();
  }, []);

  if (editing.kind === "edit" && !meta) return null;

  const save = () => {
    const words = name.trim().slice(0, MAX_NAME);
    if (!words) {
      setProblem("Give it a name.");
      return;
    }
    const clash = groupsOf(editor).find((group) => group.name.trim().toLowerCase() === words.toLowerCase() && group.id !== (editing.kind === "edit" ? editing.id : null));
    if (clash) {
      setProblem(`${clash.name} is taken.`);
      return;
    }
    try {
      if (editing.kind === "new") makeGroup(editor, editing.shapeIds, words, note.trim().slice(0, MAX_NOTE));
      else changeGroup(editor, editing.id, words, note.trim().slice(0, MAX_NOTE));
      stopEditing(editor);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error));
    }
  };

  const onKeyDown = (event: KeyboardEvent) => {
    event.stopPropagation();
    if (event.key === "Escape") {
      event.preventDefault();
      stopEditing(editor);
    } else if (event.key === "Enter" && ((event.target as HTMLElement).tagName === "INPUT" || event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      save();
    }
  };

  return (
    <div
      className="mlem-task-box mlem-group-box"
      role="dialog"
      aria-label={editing.kind === "new" ? "Make a concept" : "Edit the concept"}
      style={{ left: spot.x, top: spot.y, width: BOX_WIDTH }}
      onPointerDown={keepFromBoard}
      onPointerUp={keepFromBoard}
      onWheel={keepFromBoard}
      onKeyDown={onKeyDown}
      onKeyUp={keepFromBoard}
    >
      <div className="mlem-task-box-head">{editing.kind === "new" ? "Make a concept" : "Edit the concept"}</div>
      <input
        ref={nameRef}
        type="text"
        value={name}
        maxLength={MAX_NAME}
        placeholder="Name"
        aria-label="Name"
        onChange={(event) => setName(event.target.value)}
      />
      <textarea
        value={note}
        maxLength={MAX_NOTE}
        rows={3}
        placeholder="Note (optional)"
        aria-label="Note"
        onChange={(event) => setNote(event.target.value)}
      />
      {problem ? (
        <div className="mlem-task-box-problem" role="alert">
          {problem}
        </div>
      ) : null}
      <div className="mlem-task-box-actions">
        {editing.kind === "edit" ? (
          <button
            type="button"
            className="mlem-task-box-cancel mlem-group-remove"
            onClick={() => {
              removeGroup(editor, editing.id);
              stopEditing(editor);
            }}
          >
            Remove
          </button>
        ) : null}
        <button type="button" className="mlem-task-box-cancel" onClick={() => stopEditing(editor)}>
          Cancel
        </button>
        <button type="button" className="mlem-task-box-add" onClick={save}>
          {editing.kind === "new" ? "Make" : "Save"}
        </button>
      </div>
    </div>
  );
}

// Everything concepts and pieces put over the board, for its InFrontOfTheCanvas.
export function GroupParts() {
  return (
    <>
      <GroupOutlines />
      <PointedAt />
      <PiecesButton />
      <GroupBox />
    </>
  );
}
