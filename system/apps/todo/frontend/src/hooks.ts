// What the board asks of mlem's page (app.js), which owns the notes list, the windows (the voice note, a note's
// original wording) and talking to the app.
import type { Editor, TLShapeId } from "tldraw";
import type { NoteColor } from "./noteShape";
import type { BoardTask } from "./tasks";

export interface StickyNote {
  id: number;
  text: string;
  original_text: string | null;
  x: number;
  y: number;
  source: string;
  added_by: string;
  voice_note_id: string | null;
  said: string | null;
  created_at: string;
  updated_at: string;
  color: NoteColor;
}

export interface BoardHooks {
  // A request to mlem: the answer's JSON, or a thrown Error with mlem's reason.
  api<T>(method: string, path: string, body?: unknown): Promise<T>;
  formatTime(iso: string): string;
  openVoiceNote(id: string): void;
  openOriginal(noteId: number): void;
  shortenNote(noteId: number): void;
  showError(message: string): void;
  // The page's own list of notes follows what the board saved.
  noteSaved(note: StickyNote): void;
  noteDeleted(noteId: number): void;
  // A task's badge on the board was clicked: open the task (left out, the badge opens nothing).
  openTask?(task: BoardTask): void;
  // "Make a task" made one from what is on the board.
  taskMade?(task: BoardTask): void;
  // The plus ("Add to chat") on a piece or concept in the Pieces list was clicked: put it in the framing page's message
  // (left out, the list offers no plus).
  mention?(thing: { id: TLShapeId; name: string; kind: "piece" | "concept" }): void;
  // The link button on a piece or concept in the Pieces list was clicked: copy a link that opens mlem's board on it
  // (left out, as on a task's own board, the list offers no link).
  copyLink?(thing: { id: TLShapeId; name: string; kind: "piece" | "concept" }): void;
  // Set by the board itself: take away a new note left empty.
  dropUnsaved(id: TLShapeId): void;
}

// Each board on the page has its own: the shared board, and a task's own board while it shows.
const byEditor = new WeakMap<Editor, BoardHooks>();

export function setBoardHooks(editor: Editor, hooks: BoardHooks) {
  byEditor.set(editor, hooks);
}

// The board's hooks, or none while it is still mounting.
export function boardHooksIfMounted(editor: Editor): BoardHooks | undefined {
  return byEditor.get(editor);
}

export function boardHooks(editor: Editor): BoardHooks {
  const hooks = byEditor.get(editor);
  if (!hooks) throw new Error("The board is not mounted.");
  return hooks;
}
