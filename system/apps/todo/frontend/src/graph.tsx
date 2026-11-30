// A project's dependency graph on tldraw: each task, list and list item a card in its colour with its symbol, its code
// and number, and a line from what has to happen first to what waits on it; a list's items lead into it (a list is done
// once they are). It lays itself out (graphLayout.ts) and stays as laid out: cards cannot be moved, so no line ever
// crosses one. mlem's page mounts it over the tasks when the graph is opened: `window.mlemTldrawGraph.mount(...)`.
import { createRoot } from "react-dom/client";
import {
  ArrowToolbarItem,
  BaseBoxShapeUtil,
  DefaultContextMenu,
  DefaultToolbar,
  Editor,
  HTMLContainer,
  HandToolbarItem,
  Polyline2d,
  SVGContainer,
  SelectToolbarItem,
  ShapeUtil,
  T,
  TLComponents,
  TLShape,
  TLShapeId,
  TLUiContextMenuProps,
  TLUiOverrides,
  Tldraw,
  TldrawUiMenuGroup,
  TldrawUiMenuItem,
  Vec,
  useEditor,
  useValue,
} from "tldraw";
import { getAssetUrlsByImport } from "@tldraw/assets/imports.vite";
import { Direction, Point, layOut } from "./graphLayout";

const assetUrls = getAssetUrlsByImport();

export const NODE_SHAPE_TYPE = "mlem-node";
export const LINE_SHAPE_TYPE = "mlem-line";

export type NodeKind = "task" | "list" | "item";
// block: waits on something not done; met: on something done; part: an item leading into its list; loop: part of a
// circle (things that end up waiting on themselves).
type LineKind = "block" | "met" | "part" | "loop";

declare module "tldraw" {
  export interface TLGlobalShapePropsMap {
    [NODE_SHAPE_TYPE]: { w: number; h: number; itemId: number; kind: string; code: string; title: string; color: string; status: string; note: string; fold: string; inCircle: boolean; isOutside: boolean };
    [LINE_SHAPE_TYPE]: { points: Point[]; kind: string; color: string; removeFrom: number; removeTo: number };
  }
}

type NodeShape = TLShape<typeof NODE_SHAPE_TYPE>;
type LineShape = TLShape<typeof LINE_SHAPE_TYPE>;

// One thing on the graph, as the page knows it.
export interface GraphNode {
  id: number;
  kind: NodeKind;
  listId: number | null;
  code: string;
  title: string;
  color: string;
  status: string;
  order: number;
  note: string;
  // For a list: the button that shows or hides its items ("Show linked items (3)", "Hide items"); empty for none.
  fold: string;
  inCircle: boolean;
  // In another project: drawn faded, with its project's code.
  isOutside: boolean;
}

// A line from `from` to `to` (which waits on it). It stands for one dependency (removeFrom, removeTo), or several
// between a folded list's items and something else (0, 0), or an item's place on its list ("part").
export interface GraphLine {
  from: number;
  to: number;
  kind: LineKind;
  color: string;
  removeFrom: number;
  removeTo: number;
}

export interface GraphHooks {
  open(id: number): void;
  copyLink(id: number): void;
  toggleList(id: number): void;
  addEdge(from: number, to: number): void;
  removeEdge(from: number, to: number): void;
  showError(message: string): void;
}

const hooksByEditor = new WeakMap<Editor, GraphHooks>();

const CARD = { w: 224, h: 62 };

const SYMBOL_PATHS: Record<NodeKind, string> = {
  task: "M8 2a6 6 0 1 1 0 12A6 6 0 0 1 8 2z",
  list: "M3 3h10v10H3z",
  item: "M8 1.5 14.5 8 8 14.5 1.5 8z",
};

const STATUS_TEXT: Record<string, string> = { open: "Open", working: "Agent working", waiting: "Waiting on you", done: "Done" };

const nodeId = (id: number) => `shape:node-${id}` as TLShapeId;
const lineId = (line: GraphLine) => `shape:line-${line.from}-${line.to}` as TLShapeId;
const NODE_ID = /^shape:node-(\d+)$/;
const APART_FRAME = "shape:apart" as TLShapeId;

function itemIdOf(shapeId: string): number | null {
  const match = NODE_ID.exec(shapeId);
  return match ? Number(match[1]) : null;
}

function isGraphShape(shape: TLShape): boolean {
  return shape.type === NODE_SHAPE_TYPE || shape.type === LINE_SHAPE_TYPE || shape.id === APART_FRAME;
}

class NodeShapeUtil extends BaseBoxShapeUtil<NodeShape> {
  static override type = NODE_SHAPE_TYPE;
  static override props = { w: T.number, h: T.number, itemId: T.number, kind: T.string, code: T.string, title: T.string, color: T.string, status: T.string, note: T.string, fold: T.string, inCircle: T.boolean, isOutside: T.boolean };

  getDefaultProps(): NodeShape["props"] {
    return { ...CARD, itemId: 0, kind: "task", code: "", title: "", color: "blue", status: "open", note: "", fold: "", inCircle: false, isOutside: false };
  }

  override canResize() {
    return false;
  }

  override hideResizeHandles() {
    return true;
  }

  override hideRotateHandle() {
    return true;
  }

  override onDoubleClick(shape: NodeShape) {
    hooksByEditor.get(this.editor)?.open(shape.props.itemId);
  }

  component(shape: NodeShape) {
    return <NodeCard shape={shape} />;
  }

  getIndicatorPath(shape: NodeShape) {
    const path = new Path2D();
    path.roundRect(0, 0, shape.props.w, shape.props.h, 10);
    return path;
  }
}

function NodeCard({ shape }: { shape: NodeShape }) {
  const editor = useEditor();
  const { props } = shape;
  const kind = props.kind as NodeKind;
  return (
      <HTMLContainer className={`mlem-node kind-${kind} status-${props.status}${props.inCircle ? " in-circle" : ""}${props.isOutside ? " outside" : ""}`} data-note-color={props.color} style={{ width: props.w, height: props.h }}>
        <svg className="mlem-symbol" viewBox="0 0 16 16" aria-hidden="true">
          <path d={SYMBOL_PATHS[kind]} />
        </svg>
        <div className="mlem-node-body">
          <div className="mlem-node-title">{props.title}</div>
          <div className="mlem-node-meta">
            <span className="mlem-node-code">{props.code}</span>
            {kind === "list" && props.status !== "done" ? "" : ` · ${STATUS_TEXT[props.status] ?? props.status}`}
            {props.note ? ` · ${props.note}` : ""}
          </div>
        </div>
        {props.fold ? (
          <button
            type="button"
            className="mlem-node-fold"
            title={props.fold.startsWith("▾") ? "Hide its items" : "Show its items"}
            onPointerDown={(event) => editor.markEventAsHandled(event)}
            onClick={(event) => {
              event.stopPropagation();
              hooksByEditor.get(editor)?.toggleList(props.itemId);
            }}
          >
            {props.fold}
          </button>
        ) : null}
      </HTMLContainer>
  );
}

// A line's path with its corners rounded, and its arrowhead.
function linePath(points: Point[]): { line: string; head: string } {
  const radius = 8;
  let line = `M ${points[0].x} ${points[0].y}`;
  for (let index = 1; index < points.length - 1; index += 1) {
    const before = points[index - 1];
    const corner = points[index];
    const after = points[index + 1];
    const into = Math.min(radius, Vec.Dist(before, corner) / 2);
    const out = Math.min(radius, Vec.Dist(corner, after) / 2);
    const start = Vec.Lrp(corner, before, into / Vec.Dist(before, corner));
    const end = Vec.Lrp(corner, after, out / Vec.Dist(corner, after));
    line += ` L ${start.x} ${start.y} Q ${corner.x} ${corner.y} ${end.x} ${end.y}`;
  }
  const last = points[points.length - 1];
  const previous = points[points.length - 2];
  const direction = Vec.Sub(last, previous).uni();
  const back = Vec.Sub(last, Vec.Mul(direction, 9));
  const side = Vec.Per(direction).mul(4.5);
  line += ` L ${back.x} ${back.y}`;
  const head = `M ${last.x} ${last.y} L ${back.x + side.x} ${back.y + side.y} L ${back.x - side.x} ${back.y - side.y} Z`;
  return { line, head };
}

class LineShapeUtil extends ShapeUtil<LineShape> {
  static override type = LINE_SHAPE_TYPE;
  static override props = { points: T.arrayOf(T.object({ x: T.number, y: T.number })), kind: T.string, color: T.string, removeFrom: T.number, removeTo: T.number };

  getDefaultProps(): LineShape["props"] {
    return { points: [], kind: "block", color: "grey", removeFrom: 0, removeTo: 0 };
  }

  override canResize() {
    return false;
  }

  override hideResizeHandles() {
    return true;
  }

  override hideRotateHandle() {
    return true;
  }

  override hideSelectionBoundsFg() {
    return true;
  }

  override canBind() {
    return false;
  }

  getGeometry(shape: LineShape) {
    return new Polyline2d({ points: shape.props.points.map((point) => new Vec(point.x, point.y)) });
  }

  component(shape: LineShape) {
    const { points, kind, color } = shape.props;
    if (points.length < 2) return null;
    const { line, head } = linePath(points);
    return (
      <SVGContainer className={`mlem-line line-${kind}`} data-note-color={color}>
        <path className="mlem-line-path" d={line} />
        <path className="mlem-line-head" d={head} />
      </SVGContainer>
    );
  }

  getIndicatorPath(shape: LineShape) {
    const path = new Path2D();
    shape.props.points.forEach((point, index) => (index ? path.lineTo(point.x, point.y) : path.moveTo(point.x, point.y)));
    return path;
  }
}

// -- drawing it

interface Drawn {
  nodes: GraphNode[];
  lines: GraphLine[];
  direction: Direction;
}

function draw(editor: Editor, { nodes, lines: given, direction }: Drawn) {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const lines = given.filter((line) => byId.has(line.from) && byId.has(line.to));
  const layout = layOut(
    nodes.map((node) => node.id),
    (id) => byId.get(id)?.order ?? 0,
    lines.map((line) => ({ key: lineId(line), from: line.from, to: line.to })),
    direction,
    CARD,
  );
  editor.deleteShapes([...editor.getCurrentPageShapeIds()]);
  if (layout.apartArea) {
    const area = layout.apartArea;
    editor.createShape({ id: APART_FRAME, type: "frame", x: area.x, y: area.y, props: { w: area.w, h: area.h, name: "Not linked to anything yet" } });
  }
  for (const node of nodes) {
    const isApart = layout.apart.has(node.id);
    const box = layout.cards.get(node.id) ?? layout.apart.get(node.id);
    if (!box) continue;
    const area = layout.apartArea;
    editor.createShape<NodeShape>({
      id: nodeId(node.id),
      type: NODE_SHAPE_TYPE,
      x: isApart && area ? box.x - area.x : box.x,
      y: isApart && area ? box.y - area.y : box.y,
      ...(isApart ? { parentId: APART_FRAME } : {}),
      props: { w: box.w, h: box.h, itemId: node.id, kind: node.kind, code: node.code, title: node.title, color: node.color, status: node.status, note: node.note, fold: node.fold, inCircle: node.inCircle, isOutside: node.isOutside },
    });
  }
  for (const line of lines) {
    const key = lineId(line);
    const points = layout.lines.get(key);
    if (!points || points.length < 2) continue;
    const left = Math.min(...points.map((point) => point.x));
    const top = Math.min(...points.map((point) => point.y));
    editor.createShape<LineShape>({
      id: key,
      type: LINE_SHAPE_TYPE,
      x: left,
      y: top,
      props: { points: points.map((point) => ({ x: point.x - left, y: point.y - top })), kind: line.kind, color: line.color, removeFrom: line.removeFrom, removeTo: line.removeTo },
    });
  }
}

// An arrow the owner drew from one card to another becomes a dependency (the page redraws the graph with it); any other
// arrow is taken away.
function takeDrawnArrows(editor: Editor, allow: (change: () => void) => void) {
  if (editor.isIn("arrow") || editor.isIn("select.dragging_handle")) return;
  const hooks = hooksByEditor.get(editor);
  for (const shape of editor.getCurrentPageShapes()) {
    if (shape.type !== "arrow") continue;
    const ends = editor.getBindingsFromShape(shape.id, "arrow");
    const start = ends.find((binding) => (binding.props as { terminal: string }).terminal === "start");
    const end = ends.find((binding) => (binding.props as { terminal: string }).terminal === "end");
    const from = start ? itemIdOf(start.toId) : null;
    const to = end ? itemIdOf(end.toId) : null;
    allow(() => editor.deleteShape(shape.id));
    if (from !== null && to !== null && from !== to) hooks?.addEdge(from, to);
    else hooks?.showError("Draw the arrow from what has to happen first to what waits on it.");
  }
}

// -- the menus

function GraphContextMenu(props: TLUiContextMenuProps) {
  const editor = useEditor();
  const hooks = hooksByEditor.get(editor);
  const target = useValue(
    "what was right-clicked",
    () => {
      const shape = editor.getOnlySelectedShape();
      if (!shape) return null;
      if (shape.type === NODE_SHAPE_TYPE) {
        const props = (shape as NodeShape).props;
        return { kind: "node" as const, id: props.itemId, fold: props.fold };
      }
      if (shape.type === LINE_SHAPE_TYPE) {
        const props = (shape as LineShape).props;
        return { kind: "edge" as const, from: props.removeFrom, to: props.removeTo, isPart: props.kind === "part" };
      }
      return null;
    },
    [editor],
  );
  return (
    <DefaultContextMenu {...props}>
      {target?.kind === "node" ? (
        <TldrawUiMenuGroup id="mlem-node">
          <TldrawUiMenuItem id="mlem-open" label="mlem.open" onSelect={() => hooks?.open(target.id)} />
          <TldrawUiMenuItem id="mlem-copy-link" label="mlem.copy-link" onSelect={() => hooks?.copyLink(target.id)} />
          {target.fold ? (
            <TldrawUiMenuItem
              id="mlem-fold"
              label={target.fold.startsWith("▾") ? "mlem.hide-items" : "mlem.show-items"}
              onSelect={() => hooks?.toggleList(target.id)}
            />
          ) : null}
        </TldrawUiMenuGroup>
      ) : target?.kind === "edge" && target.from ? (
        <TldrawUiMenuGroup id="mlem-edge">
          <TldrawUiMenuItem id="mlem-remove-edge" label="mlem.remove-edge" onSelect={() => hooks?.removeEdge(target.from, target.to)} />
        </TldrawUiMenuGroup>
      ) : target?.kind === "edge" ? (
        <TldrawUiMenuGroup id="mlem-edge-info">
          <TldrawUiMenuItem id="mlem-edge-info" label={target.isPart ? "mlem.part-info" : "mlem.folded-info"} disabled onSelect={() => undefined} />
        </TldrawUiMenuGroup>
      ) : (
        <TldrawUiMenuGroup id="mlem-graph">
          <TldrawUiMenuItem
            id="mlem-fit"
            label="mlem.fit"
            onSelect={() => {
              editor.zoomToFit({ animation: { duration: 200 } });
            }}
          />
        </TldrawUiMenuGroup>
      )}
    </DefaultContextMenu>
  );
}

function GraphToolbar() {
  return (
    <DefaultToolbar>
      <SelectToolbarItem />
      <HandToolbarItem />
      <ArrowToolbarItem />
    </DefaultToolbar>
  );
}

const components: TLComponents = {
  PageMenu: null,
  MainMenu: null,
  StylePanel: null,
  ActionsMenu: null,
  QuickActions: null,
  HelpMenu: null,
  SharePanel: null,
  ContextMenu: GraphContextMenu,
  Toolbar: GraphToolbar,
};

const overrides: TLUiOverrides = {
  tools(_editor, tools) {
    return { select: tools.select, hand: tools.hand, arrow: tools.arrow };
  },
  translations: {
    en: {
      "mlem.open": "Open in mlem",
      "mlem.copy-link": "Copy link",
      "mlem.remove-edge": "Remove this dependency",
      "mlem.show-items": "Show its items",
      "mlem.hide-items": "Hide its items",
      "mlem.part-info": "On this list: remove it from the list to undo",
      "mlem.folded-info": "From the list's items: show them to change this",
      "mlem.fit": "Show the whole graph",
      "tool.arrow": "Draw a dependency (from what comes first)",
    },
  },
};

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

interface GraphOptions extends Drawn {
  licenseKey: string;
  leftInset?: number;
  hooks: GraphHooks;
}

export interface MountedGraph {
  // Settled once the graph is drawn and shown in a window that has its size.
  ready: Promise<void>;
  setGraph(nodes: GraphNode[], lines: GraphLine[], direction: Direction): void;
  focus(id: number): void;
  // Show the whole graph, clear of `leftInset` screen pixels on the left (the key, when it shows).
  fit(leftInset?: number): void;
  unmount(): void;
}

function mount(element: HTMLElement, options: GraphOptions): MountedGraph {
  let editor: Editor | null = null;
  let latest: Drawn = { nodes: options.nodes, lines: options.lines, direction: options.direction };
  let toFocus: number | null = null;
  let leftInset = options.leftInset ?? 0;
  // The first view waits for the graph's window to have its size: fitted to a window still being laid out, the graph
  // would open off to one side or tiny.
  let hasFirstView = false;
  let settleReady = () => {};
  const ready = new Promise<void>((resolve) => {
    settleReady = resolve;
  });
  const hasSize = () => {
    const box = element.getBoundingClientRect();
    return box.width > 40 && box.height > 40;
  };
  const showFirstView = () => {
    if (hasFirstView || !editor || !hasSize()) return;
    hasFirstView = true;
    editor.updateViewportScreenBounds(element);
    if (toFocus !== null) focus(toFocus);
    else fit(leftInset);
    toFocus = null;
    settleReady();
  };
  const sized = new ResizeObserver(() => {
    if (!editor || !hasSize()) return;
    editor.updateViewportScreenBounds(element);
    showFirstView();
  });
  sized.observe(element);
  // Only the graph itself changes what is drawn: while this is false, nothing on it moves, changes or goes.
  let isChanging = false;
  const allow = (change: () => void) => {
    const was = isChanging;
    isChanging = true;
    try {
      editor?.run(change, { history: "ignore" });
    } finally {
      isChanging = was;
    }
  };

  const fit = (inset = leftInset) => {
    leftInset = inset;
    if (!editor) return;
    // Measured now: the window may have changed size while the graph was put away.
    if (hasSize()) editor.updateViewportScreenBounds(element);
    const bounds = editor.getCurrentPageBounds();
    if (!bounds) return;
    const screen = editor.getViewportScreenBounds();
    const pad = 36;
    const width = Math.max(100, screen.w - inset - 2 * pad);
    const height = Math.max(100, screen.h - 2 * pad - 56);
    const zoom = Math.max(0.25, Math.min(1, width / bounds.w, height / bounds.h));
    const centreX = inset + pad + width / 2;
    const centreY = pad + height / 2;
    editor.setCamera({ x: centreX / zoom - bounds.midX, y: centreY / zoom - bounds.midY, z: zoom }, { animation: { duration: 200 } });
  };
  const focus = (id: number) => {
    if (!editor || !hasFirstView) {
      toFocus = id;
      return;
    }
    const bounds = editor.getShapePageBounds(nodeId(id));
    if (!bounds) return;
    editor.select(nodeId(id));
    editor.zoomToBounds(bounds, { targetZoom: 1, inset: 220, animation: { duration: 200 } });
  };

  const onMount = (mounted: Editor) => {
    editor = mounted;
    hooksByEditor.set(mounted, options.hooks);
    if (process.env.NODE_ENV === "development") Object.assign(window, { mlemGraphEditor: mounted });
    const stopTheme = followTheme(mounted);
    const stopMoving = mounted.sideEffects.registerBeforeChangeHandler("shape", (before, after) => (isChanging || !isGraphShape(before) ? after : before));
    const stopDeleting = mounted.sideEffects.registerBeforeDeleteHandler("shape", (shape) => {
      if (isChanging || !isGraphShape(shape)) return;
      if (shape.type === LINE_SHAPE_TYPE) {
        const { removeFrom, removeTo } = (shape as LineShape).props;
        if (removeFrom) window.setTimeout(() => options.hooks.removeEdge(removeFrom, removeTo), 0);
      }
      return false;
    });
    // Copies (Alt-drag, paste, duplicate) and writing on the board are taken straight away; drawn arrows stay until let go.
    const stopAdding = mounted.sideEffects.registerAfterCreateHandler("shape", (shape) => {
      if (isChanging || shape.type === "arrow") return;
      window.setTimeout(() => allow(() => mounted.deleteShape(shape.id)), 0);
    });
    const onEvent = (info: { name: string }) => {
      if (info.name === "pointer_up") window.setTimeout(() => takeDrawnArrows(mounted, allow), 0);
    };
    mounted.on("event", onEvent);
    redraw();
    showFirstView();
    return () => {
      stopTheme();
      stopMoving();
      stopDeleting();
      stopAdding();
      mounted.off("event", onEvent);
      editor = null;
    };
  };

  const redraw = () => {
    const mounted = editor;
    if (mounted) allow(() => draw(mounted, latest));
  };

  const keepRightClicksToTheGraph = (event: Event) => event.stopPropagation();
  element.addEventListener("contextmenu", keepRightClicksToTheGraph);

  const root = createRoot(element);
  root.render(
    <Tldraw
      licenseKey={options.licenseKey || undefined}
      assetUrls={assetUrls}
      shapeUtils={[NodeShapeUtil, LineShapeUtil]}
      components={components}
      overrides={overrides}
      options={{ maxPages: 1 }}
      onMount={onMount}
    />,
  );

  return {
    ready,
    setGraph(nodes, lines, direction) {
      latest = { nodes, lines, direction };
      redraw();
    },
    focus,
    fit,
    unmount() {
      sized.disconnect();
      element.removeEventListener("contextmenu", keepRightClicksToTheGraph);
      root.unmount();
    },
  };
}

declare global {
  interface Window {
    mlemTldrawGraph?: { mount: typeof mount };
  }
}

window.mlemTldrawGraph = { mount };
