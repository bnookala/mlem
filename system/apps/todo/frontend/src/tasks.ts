// Tasks made from things on the whiteboard. A task keeps which parts of its project's whiteboard it was made from
// (its `canvas_ref`), and the board shows a badge with the task's code on those parts: read from the project's tasks,
// so a task an agent made with a canvas_ref shows one too. "Make a task" (the selection's button, or the board's
// right-click menu) makes one from what is selected, on its own or on one of the project's lists.
import { Atom, Editor, TLShape, TLShapeId, atom } from "tldraw";
import { BoardHooks, boardHooks } from "./hooks";
import { isNoteShape } from "./noteShape";

// The parts of a project's whiteboard a task was made from (tldraw shape ids), and the frame they are in.
export interface CanvasRef {
  shape_ids: string[];
  frame_id: string | null;
  frame_name: string | null;
}

// A task as the board needs it. canvas_ref is left out by an mlem that does not keep it yet.
export interface BoardTask {
  id: number;
  title: string;
  kind: "task" | "list";
  status: string;
  code: string;
  project_id: number;
  list_id: number | null;
  canvas_ref?: CanvasRef | null;
  [field: string]: unknown;
}

interface TaskListAnswer {
  tasks: BoardTask[];
}

interface ProjectAnswer {
  id: number;
  name: string;
  code: string;
  is_default: boolean;
}

// The longest title the box fills in from the words of what is selected.
const MAX_TITLE = 200;

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

// The words a shape shows: a note's, a text's or a shape's label, a frame's name.
export function wordsOf(editor: Editor, shape: TLShape): string {
  if (isNoteShape(shape)) return shape.props.text;
  if (shape.type === "frame") return String((shape.props as { name?: string }).name ?? "");
  try {
    return editor.getShapeUtil(shape).getText(shape) ?? "";
  } catch {
    return "";
  }
}

// The frame a shape is in (itself, when it is one).
export function frameOf(editor: Editor, shape: TLShape): TLShape | null {
  if (shape.type === "frame") return shape;
  return editor.findShapeAncestor(shape, (ancestor) => ancestor.type === "frame") ?? null;
}

export function frameName(shape: TLShape): string | null {
  const name = String((shape.props as { name?: string }).name ?? "").trim();
  return name || null;
}

// What a task made from these shapes keeps of them.
export function canvasRefOf(editor: Editor, shapeIds: TLShapeId[]): CanvasRef {
  const shapes = shapeIds.map((id) => editor.getShape(id)).filter((shape): shape is TLShape => shape !== undefined);
  const frame = shapes.map((shape) => frameOf(editor, shape)).find((found) => found !== null) ?? null;
  return { shape_ids: shapes.map((shape) => shape.id), frame_id: frame?.id ?? null, frame_name: frame ? frameName(frame) : null };
}

// The title the box starts with: the words of the first selected thing that has any (a note, a text, a frame).
export function titleFrom(editor: Editor, shapeIds: TLShapeId[]): string {
  for (const id of shapeIds) {
    const shape = editor.getShape(id);
    if (!shape) continue;
    const words = wordsOf(editor, shape).replace(/\s+/g, " ").trim();
    if (words) return words.length > MAX_TITLE ? `${words.slice(0, MAX_TITLE - 1).trimEnd()}…` : words;
  }
  return "";
}

// Each board's tasks: its project's, read again whenever the board reads its drawing again (mlem changed).
export class BoardTasks {
  readonly tasks: Atom<BoardTask[]> = atom("the project's tasks", []);
  readonly project: Atom<ProjectAnswer | null> = atom("the board's project", null);
  // Which task's box is open: the shapes it is made from, or null.
  readonly making: Atom<TLShapeId[] | null> = atom("the shapes a task is being made from", null);
  private projectId: number | null;
  private reading: Promise<void> | null = null;
  private readAgain = false;

  constructor(
    private readonly editor: Editor,
    private readonly taskId: number | null,
    projectId: number | null,
  ) {
    this.projectId = projectId;
  }

  private get hooks(): BoardHooks {
    return boardHooks(this.editor);
  }

  // Whose tasks: the project's whose board it is (a task's own board is in its task's project).
  private async resolveProject(): Promise<ProjectAnswer | null> {
    const known = this.project.get();
    if (known) return known;
    const { api } = this.hooks;
    if (this.projectId === null && this.taskId !== null) {
      this.projectId = (await api<BoardTask>("GET", `/api/tasks/${this.taskId}`)).project_id;
    }
    const projects = (await api<{ projects: ProjectAnswer[] }>("GET", "/api/projects")).projects;
    const project = projects.find((each) => (this.projectId === null ? each.is_default : each.id === this.projectId)) ?? null;
    this.projectId = project?.id ?? this.projectId;
    this.project.set(project);
    return project;
  }

  // Read the project's tasks again; one read at a time, and one more after it when asked meanwhile.
  refresh(): Promise<void> {
    if (this.reading) {
      this.readAgain = true;
      return this.reading;
    }
    this.reading = (async () => {
      try {
        do {
          this.readAgain = false;
          const project = await this.resolveProject();
          if (!project) return;
          const answer = await this.hooks.api<TaskListAnswer>("GET", `/api/tasks?project=${project.id}`);
          this.tasks.set(answer.tasks);
        } while (this.readAgain);
      } catch (error) {
        console.warn("Could not read the project's tasks for the whiteboard:", message(error));
      } finally {
        this.reading = null;
      }
    })();
    return this.reading;
  }

  // The project's lists, the ones still going first (adding to a finished list opens it again).
  lists(): BoardTask[] {
    const lists = this.tasks.get().filter((task) => task.kind === "list");
    return [...lists.filter((list) => list.status !== "done"), ...lists.filter((list) => list.status === "done")];
  }

  // The tasks made from something on this board, with the parts of it still there.
  tagged(): { task: BoardTask; shapeIds: TLShapeId[] }[] {
    const found: { task: BoardTask; shapeIds: TLShapeId[] }[] = [];
    for (const task of this.tasks.get()) {
      const ids = (task.canvas_ref?.shape_ids ?? []).filter((id) => this.editor.getShape(id as TLShapeId) !== undefined);
      if (ids.length) found.push({ task, shapeIds: ids as TLShapeId[] });
    }
    return found;
  }

  startMaking(shapeIds: TLShapeId[]) {
    if (shapeIds.length) this.making.set([...shapeIds]);
  }

  stopMaking() {
    this.making.set(null);
  }

  // Add the task to mlem, in the board's project (on the list when one is given), keeping what it was made from.
  async make(fields: { title: string; listId: number | null; forAgents: boolean; shapeIds: TLShapeId[] }): Promise<BoardTask> {
    const project = await this.resolveProject();
    const canvasRef = canvasRefOf(this.editor, fields.shapeIds);
    const body: Record<string, unknown> = {
      title: fields.title,
      for_agents: fields.forAgents,
      canvas_ref: canvasRef,
      ...(fields.listId !== null ? { list_id: fields.listId } : { project_id: project?.id ?? null }),
    };
    let task: BoardTask;
    try {
      task = await this.hooks.api<BoardTask>("POST", "/api/tasks", body);
    } catch (error) {
      // An mlem that does not keep canvas_ref yet refuses the field: the task is made without it (and so no badge).
      if (!/canvas_ref/.test(message(error))) throw error;
      delete body.canvas_ref;
      task = await this.hooks.api<BoardTask>("POST", "/api/tasks", body);
      this.hooks.showError("The task is in mlem, but this mlem cannot yet mark what it was made from on the whiteboard.");
    }
    this.tasks.set([...this.tasks.get().filter((each) => each.id !== task.id), task]);
    void this.refresh();
    return task;
  }
}

const byEditor = new WeakMap<Editor, BoardTasks>();

export function setBoardTasks(editor: Editor, tasks: BoardTasks) {
  byEditor.set(editor, tasks);
}

export function boardTasks(editor: Editor): BoardTasks | undefined {
  return byEditor.get(editor);
}
