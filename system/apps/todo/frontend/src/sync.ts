// Keeps the tldraw board and mlem in step.
//
// The sticky notes are mlem's (/api/notes): each is drawn as a note shape named after it, and what the owner does to
// one on the board (writes on it, colours it, moves it, deletes it, pastes a copy, undoes any of that) is sent to mlem. A moved
// note lands on the free spot nearest where it was dropped, so no two notes ever overlap. Everything else on the
// board (drawings, shapes, text, arrows, pictures) is kept as tldraw's own records (/api/board/drawing).
//
// Changes that come from mlem (a note said in a voice note, typed in the Mac's menu bar, or changed on another
// screen) are put on the board as tldraw's "remote" changes: they are not the owner's to undo, and never sent back.
//
// The board is the shared one, or (with a task id) a task's own: its notes and drawing are that task's.
import {
  Atom,
  Editor,
  RecordsDiff,
  TLEventInfo,
  TLRecord,
  TLShapeId,
  TLShapePartial,
  atom,
  isPageId,
} from "tldraw";
import { BoardHooks, StickyNote, boardHooks } from "./hooks";
import { NOTE_SHAPE_TYPE, NoteColor, NoteShape, isNoteShape, noteIdOf, noteShapeId } from "./noteShape";
import { NoteSize, Spot, nearestFreeSpot } from "./placement";

interface BoardDrawing {
  records: TLRecord[];
  ids: string[];
  saved_at: string | null;
  tldraw_schema: unknown;
  version: number;
}

const DRAWING_RECORD_TYPES = new Set(["shape", "binding", "asset"]);
// How long the board waits after the last change before saving the drawing.
const DRAWING_SAVE_DELAY_MS = 600;
const DRAWING_RETRY_DELAY_MS = 5000;

// Whether each board draws its notes, as state its parts can follow (the palette on its left edge shows only then).
const notesShownByEditor = new WeakMap<Editor, Atom<boolean>>();

export function notesShownState(editor: Editor): Atom<boolean> {
  let state = notesShownByEditor.get(editor);
  if (!state) {
    state = atom("are the notes shown", true);
    notesShownByEditor.set(editor, state);
  }
  return state;
}

function isDrawingRecord(record: TLRecord): boolean {
  return DRAWING_RECORD_TYPES.has(record.typeName) && !isNoteShape(record);
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function sameJson(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export class BoardSync {
  // mlem's notes as last heard, by id.
  private notes = new Map<number, StickyNote>();
  private shortening = new Set<number>();
  // Notes moved on the board whose landing spot is still to be settled with mlem.
  private moving = new Set<TLShapeId>();
  private isSettlingMoves = false;
  private moveTimer: number | undefined;
  // Notes with a move or a delete on its way to mlem, which mlem's older word must not undo.
  private busyNotes = new Set<number>();
  private deleting = new Set<number>();
  // Notes not saved yet (just written, pasted, or put back by an undo) on their way to mlem.
  private saving = new Set<TLShapeId>();
  // The drawing's records changed on the board and not saved yet, and the ones being saved.
  private drawingPut = new Map<string, TLRecord>();
  private drawingRemove = new Set<string>();
  private drawingInFlight = new Set<string>();
  private drawingTimer: number | undefined;
  private isSavingDrawing = false;
  private drawingSavedAt: string | null = null;
  private hasShownSaveError = false;
  private cleanups: (() => void)[] = [];
  // Whether the notes are drawn at all: the owner can keep the shared whiteboard to what is drawn on it.
  get notesShown(): boolean {
    return notesShownState(this.editor).get();
  }

  set notesShown(isShown: boolean) {
    notesShownState(this.editor).set(isShown);
  }

  private latestNotes: { notes: StickyNote[]; shortening: number[] } = { notes: [], shortening: [] };

  constructor(
    private readonly editor: Editor,
    readonly size: NoteSize,
    private readonly taskId: number | null = null,
    private readonly projectId: number | null = null,
  ) {}

  private get hooks(): BoardHooks {
    return boardHooks(this.editor);
  }

  // Where this board's drawing is kept: a project's own board's (the default project's when none is named), or the
  // task's own.
  private drawingPath(since: string | null = null): string {
    const query = new URLSearchParams();
    if (since) query.set("since", since);
    if (this.taskId !== null) query.set("task", String(this.taskId));
    else if (this.projectId !== null) query.set("project", String(this.projectId));
    const text = query.toString();
    return `/api/board/drawing${text ? `?${text}` : ""}`;
  }

  start() {
    const { editor } = this;
    this.cleanups.push(
      editor.store.listen((entry) => this.onOwnerChange(entry.changes), { source: "user", scope: "document" }),
    );
    const onEvent = (info: TLEventInfo) => {
      if (info.type === "pointer" && info.name === "pointer_up") this.scheduleMoves();
    };
    editor.on("event", onEvent);
    this.cleanups.push(() => editor.off("event", onEvent));
    this.cleanups.push(
      editor.sideEffects.registerBeforeChangeHandler("shape", (_before, after) =>
        isNoteShape(after) ? this.keepNoteFlat(after) : after,
      ),
    );
    this.cleanups.push(
      editor.sideEffects.registerBeforeCreateHandler("shape", (shape) =>
        isNoteShape(shape) ? this.keepNoteFlat(shape) : shape,
      ),
    );
    const onLeave = () => this.saveDrawingNow();
    window.addEventListener("pagehide", onLeave);
    this.cleanups.push(() => window.removeEventListener("pagehide", onLeave));
  }

  stop() {
    this.saveDrawingNow();
    for (const cleanup of this.cleanups.splice(0)) cleanup();
    window.clearTimeout(this.moveTimer);
    window.clearTimeout(this.drawingTimer);
  }

  // A note sits straight on the page, never turned, never inside a frame or a group, always the one size: its
  // place on the board is then simply where it is, which is what keeps notes from overlapping.
  private keepNoteFlat(shape: NoteShape): NoteShape {
    const { editor, size } = this;
    let flat = shape;
    if (!isPageId(flat.parentId)) {
      const transform = editor.getShapePageTransform(flat.parentId as TLShapeId);
      const point = transform ? transform.applyToPoint({ x: flat.x, y: flat.y }) : { x: flat.x, y: flat.y };
      flat = { ...flat, parentId: editor.getCurrentPageId(), x: point.x, y: point.y };
    }
    if (flat.rotation !== 0) flat = { ...flat, rotation: 0 };
    if (flat.props.w !== size.width || flat.props.h !== size.height) {
      flat = { ...flat, props: { ...flat.props, w: size.width, h: size.height } };
    }
    return flat;
  }

  // -- the notes as mlem has them ---------------------------------------------------------------------------------

  private noteShapes(): NoteShape[] {
    return this.editor.getCurrentPageShapes().filter(isNoteShape);
  }

  private noteShape(id: TLShapeId): NoteShape | undefined {
    const shape = this.editor.getShape(id);
    return shape && isNoteShape(shape) ? shape : undefined;
  }

  private propsFor(note: StickyNote): NoteShape["props"] {
    return {
      w: this.size.width,
      h: this.size.height,
      text: note.text,
      source: note.source,
      addedBy: note.added_by,
      voiceNoteId: note.voice_note_id ?? "",
      hasOriginal: note.original_text !== null,
      createdAt: note.created_at,
      isShortening: this.shortening.has(note.id),
      color: note.color,
    };
  }

  // Changes the owner did not make on this board: not theirs to undo, and not sent back to mlem.
  private quietly(change: () => void) {
    this.editor.store.mergeRemoteChanges(change);
  }

  // Show the notes or not. Hidden, they are taken off the board (not out of mlem), and the arrows tied to them are
  // left as they were drawn; shown again, they come back with the drawing read afresh, ties and all.
  setNotesShown(isShown: boolean) {
    if (isShown === this.notesShown) return;
    this.notesShown = isShown;
    this.setNotes(this.latestNotes.notes, this.latestNotes.shortening);
    if (isShown) {
      this.drawingSavedAt = null;
      this.refreshDrawing().catch((error) => this.hooks.showError(`Could not load the board's drawing: ${message(error)}`));
    }
  }

  // Draw mlem's notes: add the new ones, follow the ones changed elsewhere, take away the ones deleted elsewhere.
  setNotes(allNotes: StickyNote[], shortening: number[]) {
    const { editor } = this;
    this.latestNotes = { notes: allNotes, shortening };
    const notes = this.notesShown ? allNotes : [];
    this.notes = new Map(notes.map((note) => [note.id, note]));
    this.shortening = new Set(shortening);
    const editingId = editor.getEditingShapeId();
    const creates: TLShapePartial<NoteShape>[] = [];
    const updates: TLShapePartial<NoteShape>[] = [];
    for (const note of notes) {
      const id = noteShapeId(note.id);
      const shape = this.noteShape(id);
      const props = this.propsFor(note);
      if (!shape) {
        if (!this.deleting.has(note.id)) creates.push({ id, type: NOTE_SHAPE_TYPE, x: note.x, y: note.y, props });
        continue;
      }
      const update: TLShapePartial<NoteShape> = { id, type: NOTE_SHAPE_TYPE };
      const isMoving = this.moving.has(id) || this.busyNotes.has(note.id) || editor.getSelectedShapeIds().includes(id) && editor.isIn("select.translating");
      if (!isMoving && (shape.x !== note.x || shape.y !== note.y)) Object.assign(update, { x: note.x, y: note.y });
      const shown = id === editingId ? { ...props, text: shape.props.text } : props;
      if (!sameJson(shape.props, shown)) update.props = shown;
      if (update.props || update.x !== undefined) updates.push(update);
    }
    const removes = this.noteShapes()
      .filter((shape) => {
        const noteId = noteIdOf(shape.id);
        return (
          noteId !== null &&
          !this.notes.has(noteId) &&
          !this.deleting.has(noteId) &&
          !this.saving.has(shape.id) &&
          shape.id !== editingId
        );
      })
      .map((shape) => shape.id);
    if (!creates.length && !updates.length && !removes.length) return;
    this.quietly(() => {
      if (creates.length) editor.createShapes(creates);
      if (updates.length) editor.updateShapes(updates);
      if (removes.length) editor.deleteShapes(removes);
    });
  }

  private noteSaved(note: StickyNote) {
    this.notes.set(note.id, note);
    this.hooks.noteSaved(note);
    const id = noteShapeId(note.id);
    const shape = this.noteShape(id);
    if (!shape) return;
    const props = this.propsFor(note);
    const shown = id === this.editor.getEditingShapeId() ? { ...props, text: shape.props.text } : props;
    if (shape.x === note.x && shape.y === note.y && sameJson(shape.props, shown)) return;
    this.quietly(() => this.editor.updateShape({ id, type: NOTE_SHAPE_TYPE, x: note.x, y: note.y, props: shown }));
  }

  // -- what the owner does on the board -----------------------------------------------------------------------------

  private onOwnerChange(changes: RecordsDiff<TLRecord>) {
    for (const record of Object.values(changes.added)) {
      if (isNoteShape(record)) this.noteAdded(record);
      else if (isDrawingRecord(record)) this.queueDrawing(record);
    }
    for (const [before, after] of Object.values(changes.updated)) {
      if (isNoteShape(after) && isNoteShape(before)) this.noteChanged(before, after);
      else if (isDrawingRecord(after)) this.queueDrawing(after);
    }
    for (const record of Object.values(changes.removed)) {
      if (isNoteShape(record)) void this.noteRemoved(record);
      else if (isDrawingRecord(record)) this.queueDrawingRemoval(record.id);
    }
  }

  private noteAdded(shape: NoteShape) {
    const noteId = noteIdOf(shape.id);
    // A note put back while its delete is still on its way is saved again once the delete is done.
    if (noteId !== null && (this.notes.has(noteId) || this.deleting.has(noteId))) return;
    // A new note is saved once something is written on it; a copy or a note put back by an undo has words already.
    if (shape.props.text) void this.saveNew(shape.id);
  }

  private noteChanged(before: NoteShape, after: NoteShape) {
    if (before.x !== after.x || before.y !== after.y) {
      this.moving.add(after.id);
      this.scheduleMoves();
    }
    if (before.props.text !== after.props.text && after.props.text) {
      const noteId = noteIdOf(after.id);
      if (noteId !== null && this.notes.has(noteId)) void this.saveText(noteId, after.props.text);
      else void this.saveNew(after.id);
    }
    // A note not saved yet takes its colour along when it is.
    if (before.props.color !== after.props.color) {
      const noteId = noteIdOf(after.id);
      if (noteId !== null && this.notes.has(noteId)) void this.saveColor(noteId, after.props.color);
    }
  }

  private async noteRemoved(shape: NoteShape) {
    const noteId = noteIdOf(shape.id);
    if (noteId === null || !this.notes.has(noteId)) return;
    this.deleting.add(noteId);
    try {
      await this.hooks.api("DELETE", `/api/notes/${noteId}`);
      this.notes.delete(noteId);
      this.hooks.noteDeleted(noteId);
    } catch (error) {
      this.hooks.showError(`Could not delete the note: ${message(error)}`);
    } finally {
      this.deleting.delete(noteId);
    }
    // Put back (an undo) while the delete was on its way: it is a new note now.
    const back = this.noteShape(shape.id);
    if (back && !this.notes.has(noteId)) void this.saveNew(back.id);
  }

  private async saveText(noteId: number, text: string) {
    try {
      this.noteSaved(await this.hooks.api<StickyNote>("PATCH", `/api/notes/${noteId}`, { text }));
    } catch (error) {
      this.hooks.showError(`Could not save the note: ${message(error)}`);
    }
  }

  private async saveColor(noteId: number, color: NoteColor) {
    try {
      this.noteSaved(await this.hooks.api<StickyNote>("PATCH", `/api/notes/${noteId}`, { color }));
    } catch (error) {
      this.hooks.showError(`Could not change the note's color: ${message(error)}`);
    }
  }

  // Save a note mlem does not have yet, then draw it as the note mlem made (named after it), keeping any arrow
  // tied to it tied.
  private async saveNew(id: TLShapeId) {
    if (this.saving.has(id)) return;
    const shape = this.noteShape(id);
    if (!shape || !shape.props.text) return;
    this.saving.add(id);
    try {
      const note = await this.hooks.api<StickyNote>("POST", "/api/notes", {
        text: shape.props.text,
        x: Math.round(shape.x),
        y: Math.round(shape.y),
        task_id: this.taskId,
        project_id: this.taskId === null ? this.projectId : null,
        color: shape.props.color,
      });
      this.notes.set(note.id, note);
      this.hooks.noteSaved(note);
      this.redrawAsSaved(id, note);
    } catch (error) {
      this.hooks.showError(`Could not save the note: ${message(error)}`);
    } finally {
      this.saving.delete(id);
    }
  }

  private redrawAsSaved(oldId: TLShapeId, note: StickyNote) {
    const { editor } = this;
    const old = this.noteShape(oldId);
    if (!old) return;
    const newId = noteShapeId(note.id);
    const wasSelected = editor.getSelectedShapeIds().includes(oldId);
    const ties = editor.getBindingsInvolvingShape(oldId).map((binding) => ({
      ...binding,
      fromId: binding.fromId === oldId ? newId : binding.fromId,
      toId: binding.toId === oldId ? newId : binding.toId,
    }));
    this.quietly(() => {
      editor.store.put([{ ...old, id: newId, x: note.x, y: note.y, props: this.propsFor(note) }]);
      if (ties.length) editor.store.put(ties);
      editor.store.remove([oldId]);
    });
    if (wasSelected) editor.select(newId);
    for (const tie of ties) this.queueDrawing(tie);
    // Written on, or coloured, again while it was being saved.
    if (old.props.text && old.props.text !== note.text) void this.saveText(note.id, old.props.text);
    if (old.props.color !== note.color) void this.saveColor(note.id, old.props.color);
  }

  dropUnsaved(id: TLShapeId) {
    if (noteIdOf(id) !== null || this.saving.has(id)) return;
    if (this.noteShape(id)) this.quietly(() => this.editor.deleteShapes([id]));
  }

  // A new note, to write on, on the free spot nearest the board point given (its middle).
  startNote(middle: Spot) {
    const { editor, size } = this;
    if (!this.notesShown) {
      this.hooks.showError("Sticky notes are hidden on this whiteboard. Turn them on in Settings, under Whiteboard.");
      return;
    }
    const wanted = { x: Math.round(middle.x - size.width / 2), y: Math.round(middle.y - size.height / 2) };
    const spot = nearestFreeSpot(wanted, this.spots(), size);
    const id = `shape:new-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}` as TLShapeId;
    editor.markHistoryStoppingPoint("new sticky note");
    editor.createShape<NoteShape>({ id, type: NOTE_SHAPE_TYPE, x: spot.x, y: spot.y, props: { createdAt: "" } });
    editor.select(id);
    const shape = this.noteShape(id);
    if (!shape) return;
    editor.setEditingShape(id);
    editor.setCurrentTool("select.editing_shape", { target: "shape", shape });
  }

  // -- notes landing clear of each other ----------------------------------------------------------------------------

  private spots(leavingOut?: TLShapeId): Spot[] {
    return this.noteShapes()
      .filter((shape) => shape.id !== leavingOut)
      .map((shape) => ({ x: shape.x, y: shape.y }));
  }

  // Where each note being dragged will land, in the order they will be settled (the dashed outlines while dragging).
  landingSpots(dragged: NoteShape[]): Spot[] {
    const at = new Map(this.noteShapes().map((shape) => [shape.id, { x: shape.x, y: shape.y }]));
    return dragged.map((shape) => {
      const others = [...at].filter(([id]) => id !== shape.id).map(([, spot]) => spot);
      const spot = nearestFreeSpot({ x: Math.round(shape.x), y: Math.round(shape.y) }, others, this.size);
      at.set(shape.id, spot);
      return spot;
    });
  }

  private scheduleMoves() {
    window.clearTimeout(this.moveTimer);
    this.moveTimer = window.setTimeout(() => void this.settleMoves(), 40);
  }

  private isDragging(): boolean {
    return this.editor.inputs.getIsDragging() || this.editor.inputs.getIsPointing();
  }

  // Land every moved note on the free spot nearest where it was dropped, then tell mlem where it is.
  private async settleMoves() {
    if (this.isSettlingMoves) return;
    this.isSettlingMoves = true;
    try {
      while (this.moving.size && !this.isDragging()) {
        const [id] = this.moving;
        this.moving.delete(id);
        const shape = this.noteShape(id);
        if (!shape) continue;
        const spot = nearestFreeSpot({ x: Math.round(shape.x), y: Math.round(shape.y) }, this.spots(id), this.size);
        if (spot.x !== shape.x || spot.y !== shape.y) {
          this.quietly(() => this.editor.updateShape({ id, type: NOTE_SHAPE_TYPE, x: spot.x, y: spot.y }));
        }
        const noteId = noteIdOf(id);
        if (noteId === null || !this.notes.has(noteId)) continue;
        this.busyNotes.add(noteId);
        try {
          this.noteSaved(await this.hooks.api<StickyNote>("PATCH", `/api/notes/${noteId}`, spot));
        } catch (error) {
          this.hooks.showError(`Could not move the note: ${message(error)}`);
        } finally {
          this.busyNotes.delete(noteId);
        }
      }
    } finally {
      this.isSettlingMoves = false;
    }
  }

  // -- everything else on the board ---------------------------------------------------------------------------------

  private queueDrawing(record: TLRecord) {
    this.drawingRemove.delete(record.id);
    this.drawingPut.set(record.id, record);
    this.scheduleDrawing(DRAWING_SAVE_DELAY_MS);
  }

  private queueDrawingRemoval(id: string) {
    this.drawingPut.delete(id);
    this.drawingRemove.add(id);
    this.scheduleDrawing(DRAWING_SAVE_DELAY_MS);
  }

  private scheduleDrawing(delay: number) {
    window.clearTimeout(this.drawingTimer);
    this.drawingTimer = window.setTimeout(() => void this.saveDrawing(), delay);
  }

  private takeDrawingChanges() {
    const put = [...this.drawingPut.keys()]
      .map((id) => this.editor.store.get(id as TLRecord["id"]) ?? this.drawingPut.get(id))
      .filter((record): record is TLRecord => record !== undefined);
    const remove = [...this.drawingRemove];
    this.drawingPut.clear();
    this.drawingRemove.clear();
    return { put, remove, tldraw_schema: this.editor.store.schema.serialize() };
  }

  private async saveDrawing() {
    if (this.isSavingDrawing) {
      this.scheduleDrawing(DRAWING_SAVE_DELAY_MS);
      return;
    }
    if (!this.drawingPut.size && !this.drawingRemove.size) return;
    const change = this.takeDrawingChanges();
    const ids = [...change.put.map((record) => record.id), ...change.remove];
    for (const id of ids) this.drawingInFlight.add(id);
    this.isSavingDrawing = true;
    try {
      await this.hooks.api("POST", this.drawingPath(), change);
      this.hasShownSaveError = false;
    } catch (error) {
      // Kept to try again, unless changed again meanwhile.
      for (const record of change.put) {
        if (!this.drawingPut.has(record.id) && !this.drawingRemove.has(record.id)) this.drawingPut.set(record.id, record);
      }
      for (const id of change.remove) if (!this.drawingPut.has(id)) this.drawingRemove.add(id);
      if (!this.hasShownSaveError) this.hooks.showError(`Could not save the board: ${message(error)}`);
      this.hasShownSaveError = true;
      this.scheduleDrawing(DRAWING_RETRY_DELAY_MS);
    } finally {
      for (const id of ids) this.drawingInFlight.delete(id);
      this.isSavingDrawing = false;
    }
  }

  // Leaving the page: send what is not saved yet, on a request that outlives the page.
  private saveDrawingNow() {
    if (!this.drawingPut.size && !this.drawingRemove.size) return;
    window.clearTimeout(this.drawingTimer);
    void fetch(this.drawingPath(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(this.takeDrawingChanges()),
      keepalive: true,
    });
  }

  private isPendingDrawing(id: string): boolean {
    return this.drawingPut.has(id) || this.drawingRemove.has(id) || this.drawingInFlight.has(id);
  }

  // Follow what is saved: on first showing, the whole drawing; after, what changed since (another screen's work).
  async refreshDrawing() {
    const { editor } = this;
    const drawing = await this.hooks.api<BoardDrawing>("GET", this.drawingPath(this.drawingSavedAt));
    this.drawingSavedAt = drawing.saved_at;
    let records = drawing.records;
    if (drawing.tldraw_schema && records.length) {
      const migrated = editor.store.schema.migrateStoreSnapshot({
        store: Object.fromEntries(records.map((record) => [record.id, record])),
        schema: drawing.tldraw_schema as ReturnType<typeof editor.store.schema.serialize>,
      });
      if (migrated.type === "success") records = Object.values(migrated.value) as TLRecord[];
      else console.warn("Could not bring the board's drawing up to this tldraw:", migrated.reason);
    }
    const kept = new Set(drawing.ids);
    const puts = records.filter((record) => !this.isPendingDrawing(record.id) && !sameJson(editor.store.get(record.id), record));
    const removes = editor.store
      .allRecords()
      .filter((record) => isDrawingRecord(record) && !kept.has(record.id) && !this.isPendingDrawing(record.id))
      .map((record) => record.id);
    if (!puts.length && !removes.length) return;
    // Shapes and pictures before the ties between them; a tie to something no longer there is left out.
    const order = (record: TLRecord) => (record.typeName === "asset" ? 0 : record.typeName === "shape" ? 1 : 2);
    puts.sort((a, b) => order(a) - order(b));
    this.quietly(() => {
      if (removes.length) editor.store.remove(removes);
      for (const record of puts) {
        if (record.typeName === "binding" && (!editor.getShape(record.fromId) || !editor.getShape(record.toId))) continue;
        try {
          editor.store.put([record]);
        } catch (error) {
          console.warn("Left out a record the board could not draw:", record.id, error);
        }
      }
    });
  }
}
