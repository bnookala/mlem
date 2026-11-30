// The embedded whiteboard (GET /embed/whiteboard?project=<id>): one project's whiteboard on a page of its own, with
// tldraw's toolbar, style panel and menus and mlem's sticky notes, kept up to date as the Whiteboard tab is. It is
// made to sit in a frame on another app's page (etch's), and talks to that page with window.postMessage:
//
//   board -> page: {type: "mlem:ready", project_id}; {type: "mlem:frames", frames: [{id, name, x, y, w, h}]} (the
//     pieces: tldraw frames) on ready and whenever a piece is added, renamed, moved or deleted; {type: "mlem:selection", shape_ids, frame_id} when the
//     selection changes; {type: "mlem:task-made", task} after "Make a task" made one; {type: "mlem:open-task", id}
//     when a task's badge is clicked; {type: "mlem:groups", groups: [{id, name, note, shape_ids, frame_id,
//     frame_name}]} (the concepts) on ready and whenever one is made, changed or removed; {type: "mlem:mention", id,
//     name, kind} when "Add to chat" on a piece or concept in the Pieces list is clicked (the page puts it in its
//     message; kind is "piece" or "concept"); {type: "mlem:layer", hidden, names_shown} (the pieces and concepts hidden on
//     this device, and whether names show on the board) on ready and whenever either changes.
//   page -> board: {type: "mlem:focus", shape_ids, animate?} brings the view to those shapes; {type: "mlem:select",
//     shape_ids}; {type: "mlem:export", request_id, shape_ids, scale?} (shape_ids ["*"]: the whole board), answered by {type: "mlem:exported",
//     request_id, png, error?}; {type: "mlem:refresh"} reads the board again; {type: "mlem:focus-mode", on} puts
//     tldraw's menus, style panel and helpers aside (or back); {type: "mlem:tool", tool} picks a tldraw tool ("frame"
//     to draw a piece) and gives the board the keyboard, so tldraw's own keys work after. The board opens on the
//     hand tool. The page keeps the Pieces list (the board's own Pieces button is not shown here): {type: "mlem:hidden",
//     ids} hides exactly those pieces and concepts on this device; {type: "mlem:names", on} shows or hides the names;
//     {type: "mlem:show", id} brings the board to a piece or concept (shown again if hidden) and selects it;
//     {type: "mlem:edit-concept", id} opens a concept's name and note for editing, with the keyboard.
//
// Messages are taken only from a page whose host is on the same parent domain as mlem's own (the host past its first
// label: etch-x.example.com may talk to todo-y.example.com), and sent only to it.
import { Editor, TLShapeId, react } from "tldraw";
import type { MountOptions, MountedBoard } from "./board";
import type { BoardHooks, StickyNote } from "./hooks";
import type { BoardTask } from "./tasks";
import { frameName, frameOf } from "./tasks";
import { groupsOf, showGroup, startEditingGroup } from "./groups";
import { hiddenPieces, isPiece, namesShown, setHiddenPieces, setNamesShown, showPiece } from "./pieces";

// The longer side of a picture of the whole board, in pixels, at most.
const WHOLE_BOARD_PIXELS = 2000;

export interface EmbedOptions {
  projectId: number;
  licenseKey: string;
}

interface Project {
  id: number;
  name: string;
  notes_on_whiteboard: boolean;
  // Its link at mlem's shared address; null while the workspace has never been shared.
  link?: string | null;
}

interface NoteBoardAnswer {
  notes: StickyNote[];
  note_width: number;
  note_height: number;
  gap: number;
  version: number;
}

interface FrameInfo {
  id: string;
  name: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

type Mount = (element: HTMLElement, options: MountOptions) => MountedBoard;

const LIVE_WAIT_SECONDS = 25;
const LIVE_RETRY_MS = 3000;
const FRAMES_DELAY_MS = 150;
const TOAST_MS = 5000;

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = response.headers.get("content-type")?.includes("application/json") ? await response.json() : null;
  if (!response.ok) throw new Error(data?.detail || `${method} ${path} failed (${response.status})`);
  return data as T;
}

// The part of a host past its first label (todo-x.example.com: example.com). A host with no dots, or an address,
// stands for itself.
function parentDomain(host: string): string {
  if (!host.includes(".") || /^[\d.]+$/.test(host) || host.includes(":")) return host;
  return host.slice(host.indexOf(".") + 1);
}

export function isSameParentDomain(origin: string, ownHost: string = location.hostname): boolean {
  try {
    return parentDomain(new URL(origin).hostname) === parentDomain(ownHost);
  } catch {
    return false;
  }
}

// The page framing this one, when it may be talked to.
function framingOrigin(): string | null {
  if (window.parent === window) return null;
  const candidates = [location.ancestorOrigins?.[0], document.referrer ? new URL(document.referrer).origin : undefined];
  return candidates.find((origin): origin is string => Boolean(origin) && isSameParentDomain(origin as string)) ?? null;
}

function formatTime(iso: string): string {
  if (!iso) return "";
  const date = new Date(iso);
  return date.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error ?? new Error("Could not read the picture."));
    reader.readAsDataURL(blob);
  });
}

// The tldraw tools the page framing the board may pick.
const PAGE_TOOLS = new Set(["select", "hand", "draw", "eraser", "arrow", "text", "geo", "line", "frame"]);

function framesOf(editor: Editor): FrameInfo[] {
  return editor
    .getCurrentPageShapes()
    .filter((shape) => shape.type === "frame")
    .map((shape) => {
      const bounds = editor.getShapePageBounds(shape.id);
      return {
        id: shape.id,
        name: frameName(shape) ?? "",
        x: Math.round(bounds?.x ?? shape.x),
        y: Math.round(bounds?.y ?? shape.y),
        w: Math.round(bounds?.w ?? 0),
        h: Math.round(bounds?.h ?? 0),
      };
    });
}

interface GroupInfo {
  id: string;
  name: string;
  note: string;
  shape_ids: string[];
  frame_id: string | null;
  frame_name: string | null;
}

function groupInfosOf(editor: Editor): GroupInfo[] {
  return groupsOf(editor).map((group) => {
    const shape = editor.getShape(group.id);
    const frame = shape ? frameOf(editor, shape) : null;
    return {
      id: group.id,
      name: group.name,
      note: group.note,
      shape_ids: group.shapeIds,
      frame_id: frame && frame.id !== group.id ? frame.id : null,
      frame_name: frame && frame.id !== group.id ? frameName(frame) : null,
    };
  });
}

function shapeIdsOf(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
}

// A small message along the top, and a window for what the board shows in mlem's own windows there.
class EmbedChrome {
  private toast: HTMLDivElement;
  private overlay: HTMLDivElement;
  private toastTimer: number | undefined;

  constructor() {
    this.toast = document.createElement("div");
    this.toast.className = "toast mlem-embed-toast";
    this.toast.setAttribute("role", "status");
    this.toast.hidden = true;
    this.overlay = document.createElement("div");
    this.overlay.className = "overlay mlem-embed-window";
    this.overlay.addEventListener("click", (event) => {
      if (event.target === this.overlay) this.closeWindow();
    });
    document.body.append(this.toast, this.overlay);
  }

  showMessage(text: string) {
    this.toast.textContent = text;
    this.toast.hidden = !text;
    window.clearTimeout(this.toastTimer);
    if (text) this.toastTimer = window.setTimeout(() => (this.toast.hidden = true), TOAST_MS);
  }

  showWindow(title: string, text: string, action?: { label: string; run: () => void }) {
    const modal = document.createElement("div");
    modal.className = "modal";
    modal.setAttribute("role", "dialog");
    const heading = document.createElement("h2");
    heading.textContent = title;
    const box = document.createElement("div");
    box.className = "original-box";
    box.textContent = text;
    const foot = document.createElement("div");
    foot.className = "modal-foot";
    const close = document.createElement("button");
    close.className = "btn";
    close.textContent = "Close";
    close.addEventListener("click", () => this.closeWindow());
    foot.append(close);
    if (action) {
      const act = document.createElement("button");
      act.className = "btn primary";
      act.dataset.variant = "primary";
      act.textContent = action.label;
      act.addEventListener("click", () => {
        this.closeWindow();
        action.run();
      });
      foot.append(act);
    }
    modal.append(heading, box, foot);
    this.overlay.replaceChildren(modal);
    this.overlay.classList.add("show");
  }

  closeWindow() {
    this.overlay.classList.remove("show");
    this.overlay.replaceChildren();
  }
}

export function startEmbed(element: HTMLElement, options: EmbedOptions, mount: Mount) {
  void runEmbed(element, options, mount).catch((error) => {
    element.textContent = `Could not open the whiteboard: ${message(error)}`;
    element.classList.add("mlem-embed-problem");
  });
}

async function runEmbed(element: HTMLElement, options: EmbedOptions, mount: Mount) {
  const { projectId } = options;
  const chrome = new EmbedChrome();
  let parentOrigin = framingOrigin();
  const post = (data: Record<string, unknown>) => {
    if (parentOrigin) window.parent.postMessage(data, parentOrigin);
  };

  let project = await api<Project>("GET", `/api/projects/${projectId}`);
  const notesPath = `/api/notes?project=${projectId}`;
  const first = await api<NoteBoardAnswer>("GET", notesPath);
  let notes = first.notes;
  let version = first.version;
  const shortening = new Set<number>();

  let board: MountedBoard | null = null;
  const redrawNotes = () => board?.setNotes(notes, [...shortening]);
  const loadNotes = async () => {
    const answer = await api<NoteBoardAnswer>("GET", notesPath);
    notes = answer.notes;
    redrawNotes();
  };
  const putNote = (note: StickyNote) => {
    notes = [...notes.filter((other) => other.id !== note.id), note];
  };

  const hooks: Omit<BoardHooks, "dropUnsaved"> = {
    api,
    formatTime,
    showError: (text) => chrome.showMessage(text),
    async openVoiceNote(id) {
      try {
        const voiceNote = await api<{ text: string; heard_at: string }>("GET", `/api/voice-notes/${id}`);
        chrome.showWindow(`Voice note · ${formatTime(voiceNote.heard_at)}`, voiceNote.text);
      } catch (error) {
        chrome.showMessage(`Could not open the voice note: ${message(error)}`);
      }
    },
    openOriginal(noteId) {
      const note = notes.find((each) => each.id === noteId);
      if (!note?.original_text) return;
      const original = note.original_text;
      chrome.showWindow("Before it was shortened", original, {
        label: "Put this back",
        run: () =>
          void api<StickyNote>("PATCH", `/api/notes/${noteId}`, { text: original })
            .then((saved) => {
              putNote(saved);
              redrawNotes();
            })
            .catch((error) => chrome.showMessage(`Could not put it back: ${message(error)}`)),
      });
    },
    async shortenNote(noteId) {
      shortening.add(noteId);
      redrawNotes();
      try {
        putNote(await api<StickyNote>("POST", `/api/notes/${noteId}/shorten`));
      } catch (error) {
        chrome.showMessage(message(error));
      } finally {
        shortening.delete(noteId);
        redrawNotes();
      }
    },
    noteSaved: putNote,
    noteDeleted(noteId) {
      notes = notes.filter((note) => note.id !== noteId);
    },
    openTask(task: BoardTask) {
      if (parentOrigin) post({ type: "mlem:open-task", id: task.id });
      else window.open(`/open/task/${task.id}`, "_blank", "noopener");
    },
    taskMade(task: BoardTask) {
      post({ type: "mlem:task-made", task });
      chrome.showMessage(`Added ${task.code || "the task"} to mlem.`);
    },
    mention(thing) {
      post({ type: "mlem:mention", id: thing.id, name: thing.name, kind: thing.kind });
    },
    // A link that opens mlem's page on this project's whiteboard, brought to the piece or concept.
    copyLink(thing) {
      const origin = project.link ? new URL(project.link).origin : location.origin;
      const link = `${origin}/?${new URLSearchParams({ project: String(projectId), view: "whiteboard", shapes: thing.id })}`;
      navigator.clipboard.writeText(link).then(
        () => chrome.showMessage(`Copied the link to ${thing.name}.`),
        () => chrome.showMessage(`Could not copy; the link is ${link}`),
      );
    },
  };

  board = mount(element, {
    licenseKey: options.licenseKey,
    size: { width: first.note_width, height: first.note_height, gap: first.gap },
    projectId,
    hooks,
  });
  board.setNotesShown(project.notes_on_whiteboard);
  redrawNotes();
  board.setShown(true);
  await board.ready;
  const editor = board.editor();
  if (!editor) throw new Error("The whiteboard did not start.");
  const mounted = board;
  // The embedded board opens on the hand: a drag moves around the board, and drawing or selecting is picked on purpose.
  editor.setCurrentTool("hand");
  // The framing page keeps the Pieces list, so the board's own Pieces button stays out of the way here.
  document.body.classList.add("mlem-embedded");

  // tldraw reads a pinch or a two-finger scroll only while the board counts as focused, and the embedded board starts
  // out not focused (the page framing it has the keyboard): it counts as focused the moment either reaches it. The
  // keyboard stays where it was, so typing in the framing page is left alone.
  window.addEventListener(
    "wheel",
    () => {
      if (!editor.getInstanceState().isFocused) editor.updateInstanceState({ isFocused: true });
    },
    { capture: true, passive: true },
  );

  // -- what the page framing it is told

  post({ type: "mlem:ready", project_id: projectId });
  let framesSent = "";
  let framesTimer: number | undefined;
  const sendFrames = () => {
    const frames = framesOf(editor);
    const text = JSON.stringify(frames);
    if (text === framesSent) return;
    framesSent = text;
    post({ type: "mlem:frames", frames });
  };
  sendFrames();
  react("tell the page about the frames", () => {
    framesOf(editor);
    window.clearTimeout(framesTimer);
    framesTimer = window.setTimeout(sendFrames, FRAMES_DELAY_MS);
  });
  let groupsSent = "";
  let groupsTimer: number | undefined;
  const sendGroups = () => {
    const groups = groupInfosOf(editor);
    const text = JSON.stringify(groups);
    if (text === groupsSent) return;
    groupsSent = text;
    post({ type: "mlem:groups", groups });
  };
  sendGroups();
  react("tell the page about the groups", () => {
    groupInfosOf(editor);
    window.clearTimeout(groupsTimer);
    groupsTimer = window.setTimeout(sendGroups, FRAMES_DELAY_MS);
  });
  // What is hidden on this device and whether names show: the page's Pieces list draws its eyes and switch from it.
  let layerSent = "";
  react("tell the page what is hidden", () => {
    const data = { hidden: [...hiddenPieces(editor)], names_shown: namesShown.get() };
    const text = JSON.stringify(data);
    if (text === layerSent) return;
    layerSent = text;
    post({ type: "mlem:layer", ...data });
  });
  let selectionSent = "";
  react("tell the page about the selection", () => {
    const shapes = editor.getSelectedShapes();
    document.body.classList.toggle("mlem-has-selection", shapes.length > 0);
    const frame = shapes.map((shape) => frameOf(editor, shape)).find((found) => found !== null) ?? null;
    const data = { shape_ids: shapes.map((shape) => shape.id), frame_id: frame?.id ?? null };
    const text = JSON.stringify(data);
    if (text === selectionSent) return;
    selectionSent = text;
    post({ type: "mlem:selection", ...data });
  });

  // -- what it asks

  const refresh = async () => {
    try {
      project = await api<Project>("GET", `/api/projects/${projectId}`);
      mounted.setNotesShown(project.notes_on_whiteboard);
    } catch (error) {
      console.warn("Could not read the project again:", message(error));
    }
    await Promise.all([loadNotes(), mounted.refreshDrawing()]);
  };

  // A frame's picture shows everything drawn over it, not only the shapes tied to it: an agent's drawing (and a shape
  // dropped onto a frame without being moved into it) sits on the page, over the frame, rather than inside it.
  const withWhatLiesInFrames = (ids: TLShapeId[]): TLShapeId[] => {
    const chosen = new Set<TLShapeId>(ids);
    const frames = ids.map((id) => editor.getShape(id)).filter((shape) => shape?.type === "frame");
    if (!frames.length) return ids;
    for (const frame of frames) {
      const area = editor.getShapePageBounds(frame!.id);
      if (!area) continue;
      for (const shape of editor.getCurrentPageShapes()) {
        if (chosen.has(shape.id) || shape.id === frame!.id) continue;
        const bounds = editor.getShapePageBounds(shape.id);
        if (!bounds) continue;
        const cx = bounds.x + bounds.w / 2;
        const cy = bounds.y + bounds.h / 2;
        if (cx >= area.x && cx <= area.x + area.w && cy >= area.y && cy <= area.y + area.h) chosen.add(shape.id);
      }
    }
    return [...chosen];
  };

  const exportShapes = async (requestId: unknown, shapeIds: string[], scale: unknown) => {
    // "*" is the whole board: everything on it, at a size that keeps its longer side to WHOLE_BOARD_PIXELS at most.
    const isWhole = shapeIds.includes("*");
    const ids = isWhole
      ? editor.getSortedChildIdsForParent(editor.getCurrentPageId())
      : withWhatLiesInFrames(shapeIds.filter((id) => editor.getShape(id as TLShapeId) !== undefined) as TLShapeId[]);
    let size = typeof scale === "number" && scale > 0 && scale <= 4 ? scale : 1;
    if (isWhole) {
      const bounds = editor.getCurrentPageBounds();
      if (bounds) size = Math.min(size, WHOLE_BOARD_PIXELS / Math.max(bounds.w, bounds.h, 1));
    }
    try {
      if (!ids.length) throw new Error(isWhole ? "Nothing is on the whiteboard yet." : "None of those shapes are on the whiteboard.");
      const picture = await editor.toImage(ids, { format: "png", background: true, scale: size });
      post({ type: "mlem:exported", request_id: requestId, png: await blobToDataUrl(picture.blob) });
    } catch (error) {
      post({ type: "mlem:exported", request_id: requestId, png: null, error: message(error) });
    }
  };

  window.addEventListener("message", (event: MessageEvent) => {
    if (event.source !== window.parent || !isSameParentDomain(event.origin)) return;
    const data = event.data as Record<string, unknown> | null;
    if (!data || typeof data !== "object" || typeof data.type !== "string") return;
    parentOrigin = event.origin;
    switch (data.type) {
      case "mlem:focus":
        mounted.focusShapes(shapeIdsOf(data.shape_ids), data.animate !== false);
        break;
      case "mlem:select":
        // Shapes picked out for the person are theirs to act on: the select tool, with its buttons over them.
        if (editor.getCurrentToolId() === "hand") editor.setCurrentTool("select");
        mounted.selectShapes(shapeIdsOf(data.shape_ids));
        break;
      case "mlem:export":
        void exportShapes(data.request_id, shapeIdsOf(data.shape_ids), data.scale);
        break;
      case "mlem:hidden":
        setHiddenPieces(editor, shapeIdsOf(data.ids) as TLShapeId[]);
        break;
      case "mlem:names":
        setNamesShown(data.on === true);
        break;
      case "mlem:show":
        if (typeof data.id === "string") {
          const shape = editor.getShape(data.id as TLShapeId);
          if (shape && isPiece(shape)) showPiece(editor, shape.id);
          else if (shape) showGroup(editor, shape.id);
        }
        break;
      case "mlem:edit-concept":
        if (typeof data.id === "string" && editor.getShape(data.id as TLShapeId)) {
          window.focus();
          editor.focus();
          startEditingGroup(editor, data.id as TLShapeId);
        }
        break;
      case "mlem:focus-mode":
        document.body.classList.toggle("mlem-focus", data.on === true);
        break;
      case "mlem:refresh":
        void refresh().catch((error) => chrome.showMessage(`Could not read the whiteboard again: ${message(error)}`));
        break;
      case "mlem:tool":
        if (typeof data.tool === "string" && PAGE_TOOLS.has(data.tool)) {
          window.focus();
          editor.focus();
          editor.setCurrentTool(data.tool);
        }
        break;
    }
  });

  // -- kept up to date: anything changing in mlem moves its version

  for (;;) {
    try {
      const answer = await api<{ version: number }>(
        "GET",
        `/api/tasks?project=${projectId}&after=${version}&wait=${LIVE_WAIT_SECONDS}`,
      );
      if (answer.version !== version) {
        version = answer.version;
        await refresh();
      }
    } catch (error) {
      console.warn("The whiteboard's live updates paused:", message(error));
      await new Promise((resolve) => setTimeout(resolve, LIVE_RETRY_MS));
    }
  }
}
