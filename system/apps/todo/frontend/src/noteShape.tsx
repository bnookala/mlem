// A sticky note drawn on the tldraw board: always the same size (so the board can keep notes from overlapping),
// never rotated or resized, written in by double-clicking it (or Enter), and with mlem's own buttons along its foot:
// the voice note it came from, what it said before Claude shortened it, Shorten when it is too long to read, and its
// colour (one of mlem's, the same on Stickies; the style panel offers them too).
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  BaseBoxShapeUtil,
  Editor,
  HTMLContainer,
  StyleProp,
  T,
  TLShape,
  TLShapeId,
  useEditor,
  useValue,
} from "tldraw";
import { boardHooks } from "./hooks";

export const NOTE_SHAPE_TYPE = "mlem-note";

// mlem's note colours (the app keeps the same list), in the order the palette shows them.
export const NOTE_COLORS = ["yellow", "orange", "red", "pink", "purple", "blue", "green", "grey"] as const;
export type NoteColor = (typeof NOTE_COLORS)[number];

// A note's colour as one of tldraw's styles: the style panel sets it on the notes selected and on the next note made.
export const NoteColorStyle = StyleProp.defineEnum("mlem:noteColor", { defaultValue: "yellow", values: [...NOTE_COLORS] });

// The colour the next new note takes on this device, on either board: the last one picked.
const NEXT_COLOR_KEY = "mlem-next-note-color";

export function nextNoteColor(): NoteColor {
  const saved = localStorage.getItem(NEXT_COLOR_KEY);
  return NOTE_COLORS.find((color) => color === saved) ?? "yellow";
}

export function rememberNextNoteColor(color: NoteColor) {
  localStorage.setItem(NEXT_COLOR_KEY, color);
}

export function colorName(color: NoteColor): string {
  return color[0].toUpperCase() + color.slice(1);
}

declare module "tldraw" {
  export interface TLGlobalShapePropsMap {
    [NOTE_SHAPE_TYPE]: {
      w: number;
      h: number;
      text: string;
      source: string;
      addedBy: string;
      voiceNoteId: string;
      hasOriginal: boolean;
      createdAt: string;
      isShortening: boolean;
      color: NoteColor;
    };
  }
}

export type NoteShape = TLShape<typeof NOTE_SHAPE_TYPE>;

// The shape a saved note is drawn as is named after the note ("shape:note-12"); a note being written, or copied, that
// mlem has not saved yet has any other id.
const SAVED_NOTE_ID = /^shape:note-(\d+)$/;

export function noteShapeId(noteId: number): TLShapeId {
  return `shape:note-${noteId}` as TLShapeId;
}

export function noteIdOf(shapeId: string): number | null {
  const match = SAVED_NOTE_ID.exec(shapeId);
  return match ? Number(match[1]) : null;
}

export function isNoteShape(record: { typeName: string; type?: unknown }): record is NoteShape {
  return record.typeName === "shape" && record.type === NOTE_SHAPE_TYPE;
}

export class NoteShapeUtil extends BaseBoxShapeUtil<NoteShape> {
  static override type = NOTE_SHAPE_TYPE;
  static override props = {
    w: T.number,
    h: T.number,
    text: T.string,
    source: T.string,
    addedBy: T.string,
    voiceNoteId: T.string,
    hasOriginal: T.boolean,
    createdAt: T.string,
    isShortening: T.boolean,
    color: NoteColorStyle,
  };

  getDefaultProps(): NoteShape["props"] {
    return {
      w: 200,
      h: 200,
      text: "",
      source: "typed",
      addedBy: "You",
      voiceNoteId: "",
      hasOriginal: false,
      createdAt: "",
      isShortening: false,
      color: "yellow",
    };
  }

  override canEdit() {
    return true;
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

  override isAspectRatioLocked() {
    return true;
  }

  component(shape: NoteShape) {
    return <NoteView shape={shape} />;
  }

  getIndicatorPath(shape: NoteShape) {
    const path = new Path2D();
    path.rect(0, 0, shape.props.w, shape.props.h);
    return path;
  }
}

function sourceText(props: NoteShape["props"]): string {
  if (props.source === "voice") return "Said";
  if (props.source === "agent") return props.addedBy;
  if (props.addedBy.startsWith("Menu bar")) return "Menu bar";
  return "";
}

// A button inside a note: tldraw leaves the press to it rather than starting a drag of the note.
function NoteButton({
  className,
  title,
  disabled,
  onClick,
  children,
  color,
  pressed,
}: {
  className: string;
  title: string;
  disabled?: boolean;
  onClick: () => void;
  children?: string;
  color?: NoteColor;
  pressed?: boolean;
}) {
  const editor = useEditor();
  return (
    <button
      type="button"
      className={className}
      title={title}
      aria-label={children ? undefined : title}
      aria-pressed={pressed}
      data-note-color={color}
      disabled={disabled}
      onPointerDown={(event) => editor.markEventAsHandled(event)}
      onClick={(event) => {
        event.stopPropagation();
        onClick();
      }}
    >
      {children}
    </button>
  );
}

function NoteView({ shape }: { shape: NoteShape }) {
  const editor = useEditor();
  const { props } = shape;
  const isEditing = useValue("is editing this note", () => editor.getEditingShapeId() === shape.id, [editor, shape.id]);
  const isSelected = useValue("is this note selected", () => editor.getSelectedShapeIds().includes(shape.id), [editor, shape.id]);
  const textRef = useRef<HTMLDivElement>(null);
  const [isLong, setIsLong] = useState(false);
  const [isPicking, setIsPicking] = useState(false);
  const noteId = noteIdOf(shape.id);

  // The palette closes once the note is let go of (a click elsewhere on the board).
  useEffect(() => {
    if (!isSelected) setIsPicking(false);
  }, [isSelected]);

  const pick = (color: NoteColor) => {
    setIsPicking(false);
    if (color === props.color) return;
    editor.markHistoryStoppingPoint("note colour");
    editor.updateShape({ id: shape.id, type: NOTE_SHAPE_TYPE, props: { color } });
    editor.setStyleForNextShapes(NoteColorStyle, color);
  };

  // A note whose words run past its foot is long: it fades out there and offers to be shortened.
  useLayoutEffect(() => {
    const text = textRef.current;
    setIsLong(text !== null && text.scrollHeight > text.clientHeight + 2);
  }, [props.text, isEditing]);

  const source = sourceText(props);
  const when = props.createdAt ? boardHooks(editor).formatTime(props.createdAt) : "New note";
  const classes = ["mlem-note", isLong && !isEditing ? "long" : "", isEditing ? "editing" : "", isSelected ? "selected" : ""].join(" ");
  return (
    <HTMLContainer className={classes} style={{ width: props.w, height: props.h }} data-note-color={props.color}>
      {isEditing ? (
        <NoteWriter shape={shape} />
      ) : (
        <div ref={textRef} className="mlem-note-text">
          {props.text}
        </div>
      )}
      {isPicking ? (
        <div className="mlem-note-foot mlem-note-palette" role="group" aria-label="Note color">
          {NOTE_COLORS.map((color) => (
            <NoteButton
              key={color}
              className="mlem-swatch"
              title={colorName(color)}
              color={color}
              pressed={color === props.color}
              onClick={() => pick(color)}
            />
          ))}
        </div>
      ) : (
        <div className="mlem-note-foot">
          <span className="mlem-note-meta" title={props.createdAt ? `Added by ${props.addedBy}, ${when}` : ""}>
            {props.voiceNoteId ? (
              <>
                <NoteButton
                  className="mlem-note-link"
                  title="The voice note it came from"
                  onClick={() => boardHooks(editor).openVoiceNote(props.voiceNoteId)}
                >
                  {source}
                </NoteButton>
                {` · ${when}`}
              </>
            ) : source ? (
              `${source} · ${when}`
            ) : (
              when
            )}
          </span>
          {noteId !== null && props.hasOriginal ? (
            <NoteButton
              className="mlem-note-act"
              title="What the note said before Claude shortened it"
              onClick={() => boardHooks(editor).openOriginal(noteId)}
            >
              Original
            </NoteButton>
          ) : null}
          {noteId !== null && (isLong || props.isShortening) && !isEditing ? (
            <NoteButton
              className="mlem-note-act"
              title="Have Claude shorten this note so it fits"
              disabled={props.isShortening}
              onClick={() => boardHooks(editor).shortenNote(noteId)}
            >
              {props.isShortening ? "Shortening…" : "Shorten"}
            </NoteButton>
          ) : null}
          <NoteButton
            className="mlem-swatch mlem-note-color"
            title="Note color"
            onClick={() => {
              editor.select(shape.id);
              setIsPicking(true);
            }}
          />
        </div>
      )}
    </HTMLContainer>
  );
}

// Put what was written on the note when writing ends (Escape, Cmd or Ctrl+Enter, or a click elsewhere).
function finishWriting(editor: Editor, id: TLShapeId, text: string) {
  // Still the note being written in (the box was only redrawn): nothing has ended.
  if (editor.isDisposed || editor.getEditingShapeId() === id) return;
  const shape = editor.getShape(id);
  if (!shape || !isNoteShape(shape)) return;
  const written = text.trim();
  if (!written) {
    // A new note left empty was never wanted; a saved note emptied keeps what it said.
    boardHooks(editor).dropUnsaved(id);
    return;
  }
  if (written !== shape.props.text) editor.updateShape({ id, type: NOTE_SHAPE_TYPE, props: { text: written } });
}

function NoteWriter({ shape }: { shape: NoteShape }) {
  const editor = useEditor();
  const [text, setText] = useState(shape.props.text);
  const latest = useRef(text);
  latest.current = text;
  const box = useRef<HTMLTextAreaElement>(null);
  // Into the box once it is drawn, after tldraw has settled where the keyboard goes.
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const element = box.current;
      if (!element) return;
      element.focus();
      element.setSelectionRange(element.value.length, element.value.length);
    });
    return () => cancelAnimationFrame(frame);
  }, []);
  useEffect(() => {
    const id = shape.id;
    return () => {
      // Writing ended: tldraw takes the box away once the note is no longer the one being edited.
      queueMicrotask(() => finishWriting(editor, id, latest.current));
    };
  }, [editor, shape.id]);
  return (
    <textarea
      ref={box}
      className="mlem-note-box"
      aria-label="What the note says"
      maxLength={5000}
      value={text}
      onChange={(event) => setText(event.target.value)}
      onPointerDown={(event) => editor.markEventAsHandled(event)}
      onWheel={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        if (event.key === "Escape" || (event.key === "Enter" && (event.metaKey || event.ctrlKey))) {
          event.preventDefault();
          event.stopPropagation();
          editor.setEditingShape(null);
          editor.setCurrentTool("select");
        }
      }}
    />
  );
}
