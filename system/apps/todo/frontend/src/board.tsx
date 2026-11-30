// mlem's sticky notes board on tldraw's whiteboard. mlem's page (app.js) loads this script when the app says to draw
// this board (GET /api/board/setup) and mounts it in the board's place: `window.mlemTldrawBoard.mount(...)`. The page
// can mount more than one: the shared board, and a task's own board while it shows.
import "tldraw/tldraw.css";
import "./board.css";
import { getAssetUrlsByImport } from "@tldraw/assets/imports.vite";
import { createRoot } from "react-dom/client";
import {
  Box,
  DefaultContextMenu,
  DefaultContextMenuContent,
  DefaultStylePanel,
  DefaultStylePanelContent,
  Editor,
  StateNode,
  TLComponents,
  TLShapeId,
  TLUiContextMenuProps,
  TLUiOverrides,
  TLUiStylePanelProps,
  Tldraw,
  react,
  useEditor,
  useStylePanelContext,
  useValue,
} from "tldraw";
import { BoardHooks, StickyNote, setBoardHooks } from "./hooks";
import {
  NOTE_COLORS,
  NOTE_SHAPE_TYPE,
  NoteColorStyle,
  NoteShapeUtil,
  colorName,
  isNoteShape,
  nextNoteColor,
  noteShapeId,
  rememberNextNoteColor,
} from "./noteShape";
import { NoteSize } from "./placement";
import "./graph";
import { BoardSync, notesShownState } from "./sync";
import { MakeTaskMenuItem, TaskParts } from "./taskTags";
import { GroupParts } from "./groups";
import { PieceShapeUtil, pieceVisibility, startPieces, unhideShapes } from "./pieces";
import { BoardTasks, setBoardTasks } from "./tasks";
import { EmbedOptions, startEmbed } from "./embed";
import { SnapshotOptions, startSnapshotEmbed } from "./snapshot";

const assetUrls = getAssetUrlsByImport();

const VIEW_KEY = "mlem-tldraw-view";
// The board first opens no smaller than this, so a note's words can be read.
const FIRST_VIEW_MIN_ZOOM = 0.7;
// A picture dropped on the board is kept inside the board's saved drawing, so it is kept small.
const MAX_PICTURE_BYTES = 3 * 1024 * 1024;
const MAX_PICTURE_SIDE = 2000;

// Each mounted board's keeper of its notes and drawing, by its editor.
const syncs = new WeakMap<Editor, BoardSync>();

// The note tool (N, or the sticky note on the toolbar): a press on the board starts a new note there, clear of the
// others, to write on.
class StickyNoteTool extends StateNode {
  static override id = "note";
  // So the style panel offers the next note's colour while the tool is picked.
  override shapeType = NOTE_SHAPE_TYPE;

  override onEnter() {
    this.editor.setCursor({ type: "cross", rotation: 0 });
  }

  // On the press's release, so the board has done with the press before the note takes the keyboard.
  override onPointerUp() {
    const point = this.editor.inputs.getCurrentPagePoint();
    this.editor.setCurrentTool("select");
    syncs.get(this.editor)?.startNote(point);
  }

  override onCancel() {
    this.editor.setCurrentTool("select");
  }
}

// While notes are dragged, a dashed outline where each will land: never over another note.
function LandingOutlines() {
  const editor = useEditor();
  const sync = syncs.get(editor);
  const spots = useValue(
    "where dragged notes will land",
    () => {
      // tldraw redraws this when what it reads changes, so it reads the drag first.
      if (!editor.isIn("select.translating") || !sync) return [];
      const dragged = editor.getSelectedShapes().filter(isNoteShape);
      const landing = sync.landingSpots(dragged);
      return landing.filter((spot, index) => spot.x !== Math.round(dragged[index].x) || spot.y !== Math.round(dragged[index].y));
    },
    [editor],
  );
  return (
    <>
      {spots.map((spot) => (
        <div
          key={`${spot.x},${spot.y}`}
          className="mlem-landing"
          style={{ left: spot.x, top: spot.y, width: sync?.size.width, height: sync?.size.height }}
        />
      ))}
    </>
  );
}

// mlem's note colours, in the style panel when notes are selected (or the note tool is picked): the same palette as
// on each note's foot and on Stickies.
function NoteColorPicker() {
  const { styles, onValueChange, onHistoryMark } = useStylePanelContext();
  const value = styles.get(NoteColorStyle);
  if (value === undefined) return null;
  return (
    <div className="tlui-style-panel__section">
      <div className="mlem-style-palette" role="group" aria-label="Note color">
        {NOTE_COLORS.map((color) => (
          <button
            key={color}
            type="button"
            className="mlem-swatch"
            data-note-color={color}
            title={colorName(color)}
            aria-pressed={value.type === "shared" && value.value === color}
            onClick={() => {
              onHistoryMark("note colour");
              onValueChange(NoteColorStyle, color);
            }}
          />
        ))}
      </div>
    </div>
  );
}

// The palette on the board's left edge, always open (the one on Stickies is the page's): the colour of the notes
// selected, or with none, of the next new note. A pick colours both. It sits under tldraw's own menus.
function NotePaletteOnTheLeft() {
  const editor = useEditor();
  const isShown = useValue("are the notes shown", () => notesShownState(editor).get(), [editor]);
  const shown = useValue(
    "the note colour to ring",
    () => {
      const shared = editor.getSharedStyles().get(NoteColorStyle);
      if (shared?.type === "mixed") return null;
      return shared?.type === "shared" ? shared.value : editor.getStyleForNextShape(NoteColorStyle);
    },
    [editor],
  );
  if (!isShown) return null;
  return (
    <div className="mlem-left-palette" role="group" aria-label="Note color">
      {NOTE_COLORS.map((color) => (
        <button
          key={color}
          type="button"
          className="mlem-swatch"
          data-note-color={color}
          title={colorName(color)}
          aria-pressed={shown === color}
          onClick={() => {
            editor.markHistoryStoppingPoint("note colour");
            editor.run(() => {
              if (editor.isIn("select")) editor.setStyleForSelectedShapes(NoteColorStyle, color);
              editor.setStyleForNextShapes(NoteColorStyle, color);
            });
          }}
        />
      ))}
    </div>
  );
}

function StylePanel(props: TLUiStylePanelProps) {
  return (
    <DefaultStylePanel {...props}>
      <NoteColorPicker />
      <DefaultStylePanelContent />
    </DefaultStylePanel>
  );
}

// Over the board: the note palette on its left edge, the concepts' names and notes (and the Pieces button), and the
// tasks made from what is on it.
function InFrontOfTheCanvas() {
  return (
    <>
      <NotePaletteOnTheLeft />
      <GroupParts />
      <TaskParts />
    </>
  );
}

// tldraw's right-click menu, with "Make a task" at its top when something is selected.
function ContextMenu(props: TLUiContextMenuProps) {
  return (
    <DefaultContextMenu {...props}>
      <MakeTaskMenuItem />
      <DefaultContextMenuContent />
    </DefaultContextMenu>
  );
}

const components: TLComponents = {
  // One board: no pages to switch between.
  PageMenu: null,
  OnTheCanvas: LandingOutlines,
  InFrontOfTheCanvas,
  ContextMenu,
  StylePanel,
};

// Room kept around shapes the view is brought to, in screen pixels.
const FOCUS_INSET = 64;

const overrides: TLUiOverrides = {
  translations: {
    en: { "tool.note": "Sticky note", "tool.frame": "Piece" },
  },
};

// tldraw's light or dark look, following the page's own colours (the workspace's theme).
function followTheme(editor: Editor): () => void {
  const apply = () => {
    const [red, green, blue] = (getComputedStyle(document.body).backgroundColor.match(/[\d.]+/g) ?? ["255", "255", "255"]).map(Number);
    const isDark = 0.2126 * red + 0.7152 * green + 0.0722 * blue < 128;
    editor.user.updateUserPreferences({ colorScheme: isDark ? "dark" : "light" });
  };
  apply();
  const observer = new MutationObserver(apply);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-ui-theme", "class", "style"] });
  return () => observer.disconnect();
}

// Open on the view the page asks for (where mlem's own board was), else where the board was last left; the first
// time, on the notes (no smaller than readable).
function restoreView(editor: Editor, view: BoardCamera | null, viewKey: string) {
  if (view && Number.isFinite(view.x) && Number.isFinite(view.y) && Number.isFinite(view.z) && view.z > 0) {
    editor.setCamera(view);
    return;
  }
  try {
    const saved = JSON.parse(localStorage.getItem(viewKey) || "null");
    if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y) && Number.isFinite(saved.z)) {
      editor.setCamera(saved);
      return;
    }
  } catch {
    // An unreadable saved view: open as the first time.
  }
  const bounds = editor.getCurrentPageBounds();
  if (!bounds) return;
  editor.zoomToBounds(bounds, { targetZoom: 1, inset: 40 });
  if (editor.getZoomLevel() < FIRST_VIEW_MIN_ZOOM) {
    editor.setCamera({ x: -bounds.minX + 20 / FIRST_VIEW_MIN_ZOOM, y: -bounds.minY + 20 / FIRST_VIEW_MIN_ZOOM, z: FIRST_VIEW_MIN_ZOOM });
  }
}

// The next note's colour is the last one picked on this device, on either board (Stickies keeps it too).
function followNextNoteColor(editor: Editor): () => void {
  editor.setStyleForNextShapes(NoteColorStyle, nextNoteColor(), { history: "ignore" });
  return react("remember the next note's colour", () => rememberNextNoteColor(editor.getStyleForNextShape(NoteColorStyle)));
}

function rememberView(editor: Editor, viewKey: string): () => void {
  let timer: number | undefined;
  return react("remember where the board is", () => {
    const camera = editor.getCamera();
    window.clearTimeout(timer);
    timer = window.setTimeout(() => localStorage.setItem(viewKey, JSON.stringify({ x: camera.x, y: camera.y, z: camera.z })), 400);
  });
}

// Where the board is shown: a point on the board is drawn on screen at (point + x, y) * z.
export interface BoardCamera {
  x: number;
  y: number;
  z: number;
}

interface MountOptions {
  licenseKey: string;
  size: NoteSize;
  hooks: Omit<BoardHooks, "dropUnsaved">;
  view?: BoardCamera | null;
  // A task's own board: its notes and drawing. Left out, a project's own board.
  taskId?: number | null;
  // Whose board, when it is a project's: the default project's when left out.
  projectId?: number | null;
}

export interface MountedBoard {
  // The board's editor, once it is up (the embedded whiteboard drives it for the page framing it).
  editor(): Editor | null;
  // Settled once the drawing is loaded and the view set: the board can be shown without it jumping.
  ready: Promise<void>;
  setNotes(notes: StickyNote[], shortening: number[]): void;
  refreshDrawing(): Promise<void>;
  showNote(noteId: number): void;
  // Open a note to write in, as a double-click on it does.
  editNote(noteId: number): void;
  // Where the board is shown, for mlem's own board to pick up from; null before it is up.
  camera(): BoardCamera | null;
  // Show the board where mlem's own board was, before it is put on screen.
  setCamera(view: BoardCamera): void;
  // The board on screen or not: only while it shows does it take the keyboard (Delete, the tool keys, undo). Put
  // away, it stops any writing on a note.
  setShown(isShown: boolean): void;
  // Draw the sticky notes, or keep the board to what is drawn on it.
  setNotesShown(isShown: boolean): void;
  // Bring the view to these shapes (all of them in sight, with room around), animated unless told not to; the ones
  // not on the board are left out, and a hidden piece or concept they are in shows again. Asked before the board is up,
  // it is done once it is.
  focusShapes(shapeIds: string[], animate?: boolean): void;
  // Select these shapes (the ones on the board).
  selectShapes(shapeIds: string[]): void;
  // Read the project's tasks again (for the badges on what tasks were made from).
  refreshTasks(): Promise<void>;
  unmount(): void;
}

function mount(element: HTMLElement, options: MountOptions): MountedBoard {
  const taskId = options.taskId ?? null;
  const projectId = options.projectId ?? null;
  const viewKey = taskId !== null ? `${VIEW_KEY}-task-${taskId}` : projectId !== null ? `${VIEW_KEY}-project-${projectId}` : VIEW_KEY;
  let sync: BoardSync | null = null;
  let editor: Editor | null = null;
  let latestNotes: { notes: StickyNote[]; shortening: number[] } | null = null;
  let notesShown = true;
  let noteToShow: number | null = null;
  let noteToEdit: number | null = null;
  let shapesToFocus: { ids: string[]; animate: boolean } | null = null;
  let tasks: BoardTasks | null = null;
  // The drawing loaded and the view set: a note can be shown or written in.
  let isReady = false;
  let settleReady = () => {};
  const ready = new Promise<void>((resolve) => {
    settleReady = resolve;
  });

  const showNote = (noteId: number) => {
    if (!editor) {
      noteToShow = noteId;
      return;
    }
    const id = noteShapeId(noteId);
    const bounds = editor.getShapePageBounds(id);
    if (!bounds) return;
    editor.select(id);
    editor.zoomToBounds(bounds, { targetZoom: Math.max(1, editor.getZoomLevel()), inset: 80, animation: { duration: 200 } });
  };

  const editNote = (noteId: number) => {
    if (!editor || !isReady) {
      noteToEdit = noteId;
      return;
    }
    const shape = editor.getShape(noteShapeId(noteId));
    if (!shape) return;
    editor.select(shape.id);
    editor.setEditingShape(shape.id);
    editor.setCurrentTool("select.editing_shape", { target: "shape", shape });
  };

  const onBoard = (shapeIds: string[]): TLShapeId[] =>
    editor ? (shapeIds.filter((id) => editor?.getShape(id as TLShapeId) !== undefined) as TLShapeId[]) : [];

  const focusShapes = (shapeIds: string[], animate = true) => {
    if (!editor || !isReady) {
      shapesToFocus = { ids: shapeIds, animate };
      return;
    }
    // A piece or concept hidden on this device shows again: the view is brought to it to see it.
    unhideShapes(editor, onBoard(shapeIds));
    const boxes = onBoard(shapeIds)
      .map((id) => editor?.getShapePageBounds(id))
      .filter((box): box is Box => box !== undefined);
    if (!boxes.length) return;
    editor.zoomToBounds(Box.Common(boxes), {
      targetZoom: 1,
      inset: FOCUS_INSET,
      animation: animate ? { duration: 320 } : undefined,
    });
  };

  const onMount = (mounted: Editor) => {
    editor = mounted;
    // The development build lends the editor to a test driving the board.
    if (process.env.NODE_ENV === "development") {
      Object.assign(window, taskId === null ? { mlemTldrawEditor: mounted } : { mlemTaskTldrawEditor: mounted });
    }
    const mountedSync = new BoardSync(mounted, options.size, taskId, projectId);
    sync = mountedSync;
    syncs.set(mounted, mountedSync);
    setBoardHooks(mounted, { ...options.hooks, dropUnsaved: (id: TLShapeId) => mountedSync.dropUnsaved(id) });
    mountedSync.notesShown = notesShown;
    mountedSync.start();
    const mountedTasks = new BoardTasks(mounted, taskId, projectId);
    tasks = mountedTasks;
    setBoardTasks(mounted, mountedTasks);
    const stopTheme = followTheme(mounted);
    const stopPieces = startPieces(mounted, viewKey);
    const stopColor = followNextNoteColor(mounted);
    if (latestNotes) mountedSync.setNotes(latestNotes.notes, latestNotes.shortening);
    let stopRemembering = () => {};
    mountedSync
      .refreshDrawing()
      .catch((error) => options.hooks.showError(`Could not load the board's drawing: ${error instanceof Error ? error.message : error}`))
      .finally(() => {
        restoreView(mounted, options.view ?? null, viewKey);
        stopRemembering = rememberView(mounted, viewKey);
        isReady = true;
        settleReady();
        if (noteToShow !== null) showNote(noteToShow);
        if (noteToEdit !== null) editNote(noteToEdit);
        if (shapesToFocus !== null) focusShapes(shapesToFocus.ids, shapesToFocus.animate);
        noteToShow = null;
        noteToEdit = null;
        shapesToFocus = null;
        void mountedTasks.refresh();
      });
    return () => {
      stopTheme();
      stopPieces();
      stopColor();
      stopRemembering();
      sync?.stop();
      sync = null;
      tasks = null;
      editor = null;
      isReady = false;
    };
  };

  // A right-click on the board is tldraw's: it opens its own menu from a right-click event of its own making, which
  // cannot be marked as handled, so the workspace's element menu (which stands aside only for a handled one) would
  // open over it. Right-clicks stop at the board, after tldraw has seen them.
  const keepRightClicksToTheBoard = (event: Event) => event.stopPropagation();
  element.addEventListener("contextmenu", keepRightClicksToTheBoard);

  const root = createRoot(element);
  root.render(
    <Tldraw
      licenseKey={options.licenseKey || undefined}
      assetUrls={assetUrls}
      shapeUtils={[NoteShapeUtil, PieceShapeUtil]}
      getShapeVisibility={pieceVisibility}
      tools={[StickyNoteTool]}
      components={components}
      overrides={overrides}
      options={{ maxPages: 1 }}
      // It may be loaded behind mlem's own board, out of sight: it takes the keyboard only once shown.
      autoFocus={false}
      maxAssetSize={MAX_PICTURE_BYTES}
      maxImageDimension={MAX_PICTURE_SIDE}
      onMount={onMount}
    />,
  );

  return {
    ready,
    editor: () => editor,
    setNotes(notes, shortening) {
      latestNotes = { notes, shortening };
      sync?.setNotes(notes, shortening);
    },
    // mlem changed: the drawing, and the tasks with it (a task made, done, or tagged elsewhere).
    refreshDrawing() {
      void tasks?.refresh();
      return sync ? sync.refreshDrawing() : Promise.resolve();
    },
    showNote,
    editNote,
    camera() {
      if (!editor) return null;
      const { x, y, z } = editor.getCamera();
      return { x, y, z };
    },
    setCamera(view) {
      if (editor && Number.isFinite(view.x) && Number.isFinite(view.y) && Number.isFinite(view.z) && view.z > 0) {
        editor.setCamera(view);
      }
    },
    setShown(isShown) {
      if (!editor) return;
      if (isShown) {
        // Picked on Stickies meanwhile, perhaps.
        if (editor.getStyleForNextShape(NoteColorStyle) !== nextNoteColor()) {
          editor.setStyleForNextShapes(NoteColorStyle, nextNoteColor(), { history: "ignore" });
        }
        editor.focus();
      } else {
        editor.blur();
      }
    },
    setNotesShown(isShown) {
      notesShown = isShown;
      sync?.setNotesShown(isShown);
    },
    focusShapes,
    selectShapes(shapeIds) {
      if (editor) editor.select(...onBoard(shapeIds));
    },
    refreshTasks() {
      return tasks ? tasks.refresh() : Promise.resolve();
    },
    unmount() {
      element.removeEventListener("contextmenu", keepRightClicksToTheBoard);
      root.unmount();
    },
  };
}

declare global {
  interface Window {
    mlemTldrawBoard?: {
      mount: typeof mount;
      embed?: (element: HTMLElement, options: EmbedOptions) => void;
      // A saved version of a project's whiteboard, read only (etch's history view).
      snapshot?: (element: HTMLElement, options: SnapshotOptions) => void;
    };
  }
}

export type { MountOptions };
window.mlemTldrawBoard = {
  mount,
  embed: (element, options) => startEmbed(element, options, mount),
  snapshot: startSnapshotEmbed,
};
