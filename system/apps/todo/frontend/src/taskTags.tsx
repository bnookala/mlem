// What the whiteboard shows of tasks made from it: a badge with the task's code at the top right of what each task was
// made from (clicked, it opens the task), and "Make a task" for what is selected (a button over the selection, and a
// row in the board's right-click menu), which opens a small box to make one.
import { KeyboardEvent, SyntheticEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  Box,
  Editor,
  TLShapeId,
  TldrawUiMenuGroup,
  TldrawUiMenuItem,
  useEditor,
  useValue,
} from "tldraw";
import { groupMetaOf, isNamingGroup, startGrouping } from "./groups";
import { isPiece, makePiece } from "./pieces";
import { isNoteShape } from "./noteShape";
import { boardHooks } from "./hooks";
import { BoardTask, BoardTasks, boardTasks, canvasRefOf, titleFrom } from "./tasks";

// Room kept between the selection and the button or box over it, in screen pixels.
const SELECTION_GAP = 12;
const BOX_WIDTH = 280;

function boundsOf(editor: Editor, shapeIds: TLShapeId[]): Box | null {
  const boxes = shapeIds.map((id) => editor.getShapePageBounds(id)).filter((box): box is Box => box !== undefined);
  return boxes.length ? Box.Common(boxes) : null;
}

// Keep a press, a key, or a scroll inside the button or box from reaching the board under it.
function keepFromBoard(event: SyntheticEvent) {
  event.stopPropagation();
}

function openTask(editor: Editor, task: BoardTask) {
  boardHooks(editor).openTask?.(task);
}

// A badge just above the top right of what each task was made from: the task's code, or for several tasks made from
// the same thing, "N tasks", which opens their list (a row of codes would run across the board).
function TaskBadges({ tasks }: { tasks: BoardTasks }) {
  const editor = useEditor();
  const [openAt, setOpenAt] = useState<string | null>(null);
  useEffect(() => {
    if (!openAt) return;
    const close = (event: PointerEvent) => {
      if (!(event.target as HTMLElement).closest?.(".mlem-task-badges")) setOpenAt(null);
    };
    window.addEventListener("pointerdown", close, true);
    return () => window.removeEventListener("pointerdown", close, true);
  }, [openAt]);
  const groups = useValue(
    "where each task's badge sits",
    () => {
      editor.getCamera();
      const byAnchor = new Map<string, { key: string; x: number; y: number; tasks: BoardTask[] }>();
      for (const { task, shapeIds } of tasks.tagged()) {
        const bounds = boundsOf(editor, shapeIds);
        if (!bounds) continue;
        const corner = editor.pageToViewport({ x: bounds.maxX, y: bounds.minY });
        const key = `${Math.round(corner.x)},${Math.round(corner.y)}`;
        const group = byAnchor.get(key) ?? { key, x: corner.x, y: corner.y, tasks: [] };
        group.tasks.push(task);
        byAnchor.set(key, group);
      }
      return [...byAnchor.values()];
    },
    [editor, tasks],
  );
  return (
    <>
      {groups.map((group) => {
        if (group.tasks.length === 1) {
          const [task] = group.tasks;
          return (
            <div key={group.key} className="mlem-task-badges" style={{ left: group.x, top: group.y }}>
              <button
                type="button"
                className="mlem-task-badge"
                data-task-id={task.id}
                data-done={task.status === "done" ? "" : undefined}
                title={`${task.title}${task.status === "done" ? " (done)" : ""}. Open it in mlem.`}
                onPointerDown={keepFromBoard}
                onClick={() => openTask(editor, task)}
              >
                {task.code || `#${task.id}`}
              </button>
            </div>
          );
        }
        const open = group.tasks.filter((task) => task.status !== "done").length;
        return (
          <div key={group.key} className="mlem-task-badges" style={{ left: group.x, top: group.y }}>
            <button
              type="button"
              className="mlem-task-badge mlem-task-count"
              data-done={open === 0 ? "" : undefined}
              aria-expanded={openAt === group.key}
              title={`${group.tasks.length} tasks made from this, ${open} still to do: click to see them`}
              onPointerDown={keepFromBoard}
              onClick={() => setOpenAt(openAt === group.key ? null : group.key)}
            >
              {group.tasks.length} tasks
            </button>
            {openAt === group.key ? (
              <div className="mlem-task-list" role="menu" onPointerDown={keepFromBoard} onWheel={keepFromBoard}>
                {group.tasks.map((task) => (
                  <button
                    key={task.id}
                    type="button"
                    role="menuitem"
                    className="mlem-task-row"
                    data-task-id={task.id}
                    data-done={task.status === "done" ? "" : undefined}
                    title="Open it in mlem"
                    onClick={() => {
                      setOpenAt(null);
                      openTask(editor, task);
                    }}
                  >
                    <b>{task.code || `#${task.id}`}</b>
                    <span>{task.title}</span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>
        );
      })}
    </>
  );
}

// "Make a task", "Make a piece" and "Make a concept" over what is selected, while nothing else is going on. A piece
// selected offers no piece or concept of its own; sticky notes go in neither.
function SelectionButton({ tasks }: { tasks: BoardTasks }) {
  const editor = useEditor();
  const spot = useValue(
    "where the selection's button sits",
    () => {
      if (tasks.making.get() !== null || isNamingGroup(editor) || !editor.isIn("select.idle") || editor.getEditingShapeId() !== null) return null;
      const ids = editor.getSelectedShapeIds();
      if (!ids.length) return null;
      const bounds = editor.getSelectionPageBounds();
      if (!bounds) return null;
      const top = editor.pageToViewport({ x: bounds.midX, y: bounds.minY });
      const bottom = editor.pageToViewport({ x: bounds.midX, y: bounds.maxY });
      const isAbove = top.y > 56;
      const only = ids.length === 1 ? editor.getShape(ids[0]) : undefined;
      const isGroup = only !== undefined && groupMetaOf(only) !== null;
      const shapes = ids.map((id) => editor.getShape(id));
      const isDrawn = shapes.some((shape) => shape !== undefined && !isNoteShape(shape) && !isPiece(shape));
      const hasPiece = shapes.some((shape) => isPiece(shape));
      return {
        x: top.x,
        y: isAbove ? top.y - SELECTION_GAP : bottom.y + SELECTION_GAP,
        isAbove,
        isGroup,
        canPiece: isDrawn && !hasPiece,
        canConcept: isGroup || (isDrawn && !hasPiece),
      };
    },
    [editor, tasks],
  );
  if (!spot) return null;
  return (
    <div
      className="mlem-selection-bar"
      data-above={spot.isAbove ? "" : undefined}
      style={{ left: spot.x, top: spot.y }}
      onPointerDown={keepFromBoard}
    >
      <button type="button" onClick={() => tasks.startMaking(editor.getSelectedShapeIds())}>
        Make a task
      </button>
      {spot.canPiece ? (
        <button
          type="button"
          className="mlem-selection-group"
          onClick={() => {
            const id = makePiece(editor, editor.getSelectedShapeIds());
            editor.setEditingShape(id);
          }}
        >
          Make a piece
        </button>
      ) : null}
      {spot.canConcept ? (
        <button type="button" className="mlem-selection-group" onClick={() => startGrouping(editor, editor.getSelectedShapeIds())}>
          {spot.isGroup ? "Edit concept" : "Make a concept"}
        </button>
      ) : null}
    </div>
  );
}

// The box a task is made in: its title, the list it goes on (or on its own), and whether agents can work on it.
function MakeTaskBox({ tasks }: { tasks: BoardTasks }) {
  const editor = useEditor();
  const shapeIds = useValue("the shapes a task is being made from", () => tasks.making.get(), [tasks]);
  if (!shapeIds) return null;
  return <MakeTaskForm key={shapeIds.join(",")} tasks={tasks} shapeIds={shapeIds} editor={editor} />;
}

function MakeTaskForm({ tasks, shapeIds, editor }: { tasks: BoardTasks; shapeIds: TLShapeId[]; editor: Editor }) {
  const [title, setTitle] = useState(() => titleFrom(editor, shapeIds));
  const lists = useValue("the project's lists", () => tasks.lists(), [tasks]);
  const project = useValue("the board's project", () => tasks.project.get(), [tasks]);
  // The list made for the selection's frame, if there is one, until the owner picks; the lists may come in after the
  // box opens.
  const frameId = canvasRefOf(editor, shapeIds).frame_id;
  const listForFrame = frameId ? (lists.find((list) => list.canvas_ref?.frame_id === frameId)?.id ?? null) : null;
  const [pickedList, setListId] = useState<number | null | undefined>(undefined);
  const listId = pickedList === undefined ? listForFrame : pickedList;
  const [forAgents, setForAgents] = useState(false);
  const [isAdding, setIsAdding] = useState(false);
  const [problem, setProblem] = useState("");
  const titleRef = useRef<HTMLInputElement>(null);
  const spot = useValue(
    "where the task box sits",
    () => {
      const bounds = boundsOf(editor, shapeIds);
      const viewport = editor.getViewportScreenBounds();
      if (!bounds) return { x: viewport.w / 2, y: 80 };
      const below = editor.pageToViewport({ x: bounds.midX, y: bounds.maxY });
      const above = editor.pageToViewport({ x: bounds.midX, y: bounds.minY });
      const x = Math.min(Math.max(below.x, BOX_WIDTH / 2 + 8), viewport.w - BOX_WIDTH / 2 - 8);
      // Under the selection when there is room for the box there, else over it, else at the top.
      if (below.y + 240 < viewport.h) return { x, y: Math.max(below.y + SELECTION_GAP, 8) };
      if (above.y - 240 > 0) return { x, y: above.y - SELECTION_GAP - 230 };
      return { x, y: 8 };
    },
    [editor, shapeIds],
  );

  useEffect(() => {
    void tasks.refresh();
  }, [tasks]);

  useLayoutEffect(() => {
    titleRef.current?.focus();
    titleRef.current?.select();
  }, []);

  const add = async () => {
    const words = title.trim();
    if (!words || isAdding) {
      if (!words) setProblem("Give the task a title.");
      return;
    }
    setIsAdding(true);
    setProblem("");
    try {
      const task = await tasks.make({ title: words, listId, forAgents, shapeIds });
      tasks.stopMaking();
      boardHooks(editor).taskMade?.(task);
    } catch (error) {
      setProblem(`Could not add it: ${error instanceof Error ? error.message : error}`);
      setIsAdding(false);
    }
  };

  const onKeyDown = (event: KeyboardEvent) => {
    event.stopPropagation();
    if (event.key === "Escape") {
      event.preventDefault();
      tasks.stopMaking();
      editor.focus();
    } else if (event.key === "Enter" && (event.target as HTMLElement).tagName === "INPUT") {
      event.preventDefault();
      void add();
    }
  };

  return (
    <div
      className="mlem-task-box"
      role="dialog"
      aria-label="Make a task"
      style={{ left: spot.x, top: spot.y, width: BOX_WIDTH }}
      onPointerDown={keepFromBoard}
      onPointerUp={keepFromBoard}
      onWheel={keepFromBoard}
      onKeyDown={onKeyDown}
      onKeyUp={keepFromBoard}
    >
      <div className="mlem-task-box-head">New task{project ? ` in ${project.name}` : ""}</div>
      <input
        ref={titleRef}
        type="text"
        value={title}
        maxLength={500}
        placeholder="What needs doing"
        aria-label="Title"
        onChange={(event) => setTitle(event.target.value)}
      />
      <select
        aria-label="List"
        value={listId === null ? "" : String(listId)}
        onChange={(event) => setListId(event.target.value ? Number(event.target.value) : null)}
      >
        <option value="">On its own</option>
        {lists.map((list) => (
          <option key={list.id} value={String(list.id)}>
            On the list: {list.title}
            {list.status === "done" ? " (done)" : ""}
          </option>
        ))}
      </select>
      <label className="mlem-task-box-check">
        <input type="checkbox" checked={forAgents} onChange={(event) => setForAgents(event.target.checked)} />
        Agents can work on this
      </label>
      {problem ? (
        <div className="mlem-task-box-problem" role="alert">
          {problem}
        </div>
      ) : null}
      <div className="mlem-task-box-actions">
        <button
          type="button"
          className="mlem-task-box-cancel"
          onClick={() => {
            tasks.stopMaking();
            editor.focus();
          }}
        >
          Cancel
        </button>
        <button type="button" className="mlem-task-box-add" disabled={isAdding} onClick={() => void add()}>
          {isAdding ? "Adding…" : "Add to mlem"}
        </button>
      </div>
    </div>
  );
}

// Everything tasks put over the board, for its InFrontOfTheCanvas.
export function TaskParts() {
  const editor = useEditor();
  const tasks = boardTasks(editor);
  if (!tasks) return null;
  return (
    <>
      <TaskBadges tasks={tasks} />
      <SelectionButton tasks={tasks} />
      <MakeTaskBox tasks={tasks} />
    </>
  );
}

// "Make a task" in the board's right-click menu, when something is selected.
export function MakeTaskMenuItem() {
  const editor = useEditor();
  const tasks = boardTasks(editor);
  const hasSelection = useValue("is something selected", () => editor.getSelectedShapeIds().length > 0, [editor]);
  if (!tasks || !hasSelection) return null;
  return (
    <TldrawUiMenuGroup id="mlem-tasks">
      <TldrawUiMenuItem
        id="mlem-make-task"
        label="Make a task"
        readonlyOk={false}
        onSelect={() => tasks.startMaking(editor.getSelectedShapeIds())}
      />
    </TldrawUiMenuGroup>
  );
}
