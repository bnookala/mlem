// A saved version of a project's whiteboard, read only (GET /embed/whiteboard?project=<id>&snapshot=1): the page
// framing it (etch's history view) hands it the version's drawn records and sticky notes, and it draws them on a board
// of its own that never reads or saves mlem's live board. It talks to that page with window.postMessage:
//
//   board -> page: {type: "mlem:ready", project_id, snapshot: true} once it can take a version;
//     {type: "mlem:snapshot-shown", key} once a version is drawn; {type: "mlem:key", key} for an arrow key pressed on it
//     (the page steps through versions with them).
//   page -> board: {type: "mlem:snapshot", key, records, tldraw_schema, notes, note_size} draws that version in place of
//     the one shown (the view stays where it was, or fits the drawing the first time); {type: "mlem:focus", shape_ids,
//     animate?} brings the view to those shapes.
//
// As the live embed, it takes messages only from a page on the same parent domain as mlem's own.
import { getAssetUrlsByImport } from "@tldraw/assets/imports.vite";
import { createRoot } from "react-dom/client";
import { Box, Editor, TLComponents, TLRecord, TLShapeId, Tldraw } from "tldraw";
import { setBoardHooks } from "./hooks";
import { NOTE_SHAPE_TYPE, NoteColor, NoteShapeUtil, noteShapeId } from "./noteShape";
import { PieceShapeUtil } from "./pieces";

const assetUrls = getAssetUrlsByImport();

// What a version's drawing may hold (everything else in tldraw's store is the board's own, not the drawing's).
const DRAWING_RECORD_TYPES = new Set(["shape", "binding", "asset"]);
const FOCUS_INSET = 64;

export interface SnapshotOptions {
  projectId: number;
  licenseKey: string;
}

interface SnapshotNote {
  id: number;
  text: string;
  original_text?: string | null;
  x: number;
  y: number;
  source?: string;
  added_by?: string;
  voice_note_id?: string | null;
  created_at?: string;
  color?: NoteColor;
}

interface SnapshotMessage {
  key?: unknown;
  records?: unknown;
  tldraw_schema?: unknown;
  notes?: unknown;
  note_size?: { width?: number; height?: number };
}

function parentDomain(host: string): string {
  if (!host.includes(".") || /^[\d.]+$/.test(host) || host.includes(":")) return host;
  return host.slice(host.indexOf(".") + 1);
}

function isSameParentDomain(origin: string): boolean {
  try {
    return parentDomain(new URL(origin).hostname) === parentDomain(location.hostname);
  } catch {
    return false;
  }
}

function framingOrigin(): string | null {
  if (window.parent === window) return null;
  const candidates = [location.ancestorOrigins?.[0], document.referrer ? new URL(document.referrer).origin : undefined];
  return candidates.find((origin): origin is string => Boolean(origin) && isSameParentDomain(origin as string)) ?? null;
}

function formatTime(iso: string): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

// One board's look and nothing else: no page menu, no style panel, no menus (it is read only).
const components: TLComponents = {
  PageMenu: null,
  StylePanel: null,
  MainMenu: null,
  ActionsMenu: null,
  QuickActions: null,
  HelperButtons: null,
  ContextMenu: null,
  Toolbar: null,
};

// The version's records brought up to this tldraw (they may have been saved under an older one).
function migrated(editor: Editor, records: TLRecord[], schema: unknown): TLRecord[] {
  if (!schema || !records.length) return records;
  const answer = editor.store.schema.migrateStoreSnapshot({
    store: Object.fromEntries(records.map((record) => [record.id, record])),
    schema: schema as ReturnType<typeof editor.store.schema.serialize>,
  });
  if (answer.type === "success") return Object.values(answer.value) as TLRecord[];
  console.warn("Could not bring the version's drawing up to this tldraw:", answer.reason);
  return records;
}

function noteRecords(editor: Editor, notes: SnapshotNote[], width: number, height: number): TLRecord[] {
  const pageId = editor.getCurrentPageId();
  return notes.map((note, index) => {
    const base = editor.getShapeUtil(NOTE_SHAPE_TYPE).getDefaultProps();
    return {
      id: noteShapeId(note.id),
      typeName: "shape",
      type: NOTE_SHAPE_TYPE,
      parentId: pageId,
      // Notes sit over everything drawn, as on the live board.
      index: `a9${String(index).padStart(6, "0")}`,
      x: note.x,
      y: note.y,
      rotation: 0,
      isLocked: false,
      opacity: 1,
      meta: {},
      props: {
        ...base,
        w: width,
        h: height,
        text: note.text,
        source: note.source ?? "",
        addedBy: note.added_by ?? "",
        voiceNoteId: note.voice_note_id ?? "",
        hasOriginal: Boolean(note.original_text),
        createdAt: note.created_at ?? "",
        isShortening: false,
        color: note.color ?? "yellow",
      },
    } as unknown as TLRecord;
  });
}

export function startSnapshotEmbed(element: HTMLElement, options: SnapshotOptions) {
  let parentOrigin = framingOrigin();
  const post = (data: Record<string, unknown>) => {
    if (parentOrigin) window.parent.postMessage(data, parentOrigin);
  };
  let editor: Editor | null = null;
  let waiting: SnapshotMessage | null = null;
  let isFirst = true;

  const show = (message: SnapshotMessage) => {
    if (!editor) {
      waiting = message;
      return;
    }
    const board = editor;
    const drawn = Array.isArray(message.records) ? (message.records as TLRecord[]) : [];
    const notes = Array.isArray(message.notes) ? (message.notes as SnapshotNote[]) : [];
    const width = message.note_size?.width ?? 200;
    const height = message.note_size?.height ?? 200;
    const records = migrated(board, drawn.filter((record) => DRAWING_RECORD_TYPES.has(record?.typeName)), message.tldraw_schema);
    const order = (record: TLRecord) => (record.typeName === "asset" ? 0 : record.typeName === "shape" ? 1 : 2);
    records.sort((a, b) => order(a) - order(b));
    board.store.mergeRemoteChanges(() => {
      const old = board.store
        .allRecords()
        .filter((record) => DRAWING_RECORD_TYPES.has(record.typeName))
        .map((record) => record.id);
      if (old.length) board.store.remove(old);
      for (const record of [...records, ...noteRecords(board, notes, width, height)]) {
        if (record.typeName === "binding") {
          const tie = record as TLRecord & { fromId: TLShapeId; toId: TLShapeId };
          if (!board.store.get(tie.fromId) || !board.store.get(tie.toId)) continue;
        }
        try {
          board.store.put([record]);
        } catch (error) {
          console.warn("Left out a record the board could not draw:", record.id, error);
        }
      }
    });
    if (isFirst) {
      isFirst = false;
      const bounds = board.getCurrentPageBounds();
      if (bounds) board.zoomToBounds(bounds, { targetZoom: 1, inset: 40 });
    }
    post({ type: "mlem:snapshot-shown", key: message.key ?? null });
  };

  const focus = (shapeIds: string[], animate: boolean) => {
    if (!editor) return;
    const board = editor;
    const boxes = shapeIds
      .map((id) => board.getShapePageBounds(id as TLShapeId))
      .filter((box): box is Box => box !== undefined);
    if (!boxes.length) return;
    board.zoomToBounds(Box.Common(boxes), { targetZoom: 1, inset: FOCUS_INSET, animation: animate ? { duration: 320 } : undefined });
  };

  window.addEventListener("message", (event: MessageEvent) => {
    if (event.source !== window.parent || !isSameParentDomain(event.origin)) return;
    const data = event.data as Record<string, unknown> | null;
    if (!data || typeof data !== "object" || typeof data.type !== "string") return;
    parentOrigin = event.origin;
    if (data.type === "mlem:snapshot") show(data as SnapshotMessage);
    else if (data.type === "mlem:focus" && Array.isArray(data.shape_ids)) {
      focus(data.shape_ids.filter((id): id is string => typeof id === "string"), data.animate !== false);
    }
  });

  // The page steps through versions with the arrow keys; a click on this board takes the keyboard, so they are passed on.
  window.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") post({ type: "mlem:key", key: event.key });
  });

  // A right-click stays on the board (the workspace's element menu would open over tldraw's, as on the live board).
  element.addEventListener("contextmenu", (event) => event.stopPropagation());
  createRoot(element).render(
    <Tldraw
      licenseKey={options.licenseKey || undefined}
      assetUrls={assetUrls}
      shapeUtils={[NoteShapeUtil, PieceShapeUtil]}
      components={components}
      options={{ maxPages: 1 }}
      autoFocus={false}
      onMount={(mounted) => {
        editor = mounted;
        mounted.updateInstanceState({ isReadonly: true });
        setBoardHooks(mounted, {
          api: () => Promise.reject(new Error("A saved version is read only.")),
          formatTime,
          openVoiceNote: () => {},
          openOriginal: () => {},
          shortenNote: () => {},
          showError: () => {},
          noteSaved: () => {},
          noteDeleted: () => {},
          dropUnsaved: () => {},
        });
        if (process.env.NODE_ENV === "development") Object.assign(window, { mlemSnapshotEditor: mounted });
        post({ type: "mlem:ready", project_id: options.projectId, snapshot: true });
        if (waiting) {
          const message = waiting;
          waiting = null;
          show(message);
        }
        return () => {
          editor = null;
        };
      }}
    />,
  );
}
