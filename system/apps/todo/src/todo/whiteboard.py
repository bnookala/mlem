"""The tldraw whiteboard in an agent's terms: what is drawn on it, read back plainly, and the shapes, text, frames and
arrows an agent draws, made into tldraw's own records.

Everything on the whiteboard besides the sticky notes is kept as tldraw's records (the store's ``board_records``),
which the board's page loads and follows live. mlem's MCP tools (mcp_server.py) read and draw through this module:
drawn records come out as plain summaries, and what an agent draws goes in as records in the form tldraw itself
writes them (taken from records the real board made), so the page puts them on the board as its own. Those forms
belong to one tldraw: ``TLDRAW_VERSION`` names it, and a test holds it to the board's, so an upgrade takes them anew.

What an agent draws goes under the sticky notes (an index below the notes'), so a frame or a shape drawn around notes
never covers them; frames lowest, then shapes, then text, then arrows.
"""

import re
import secrets
import string
from collections.abc import Callable
from typing import Any, Final

from imbue.imbue_common.frozen_model import FrozenModel

from todo.board import NOTE_HEIGHT, NOTE_WIDTH, note_shape_id

TLDRAW_VERSION: Final[str] = "5.6.0"
PAGE_ID: Final[str] = "page:page"

COLORS: Final[tuple[str, ...]] = (
    "black",
    "grey",
    "light-violet",
    "violet",
    "blue",
    "light-blue",
    "yellow",
    "orange",
    "green",
    "light-green",
    "light-red",
    "red",
    "white",
)
FILLS: Final[tuple[str, ...]] = ("none", "semi", "solid", "pattern")
SIZES: Final[tuple[str, ...]] = ("s", "m", "l", "xl")
GEO_KINDS: Final[tuple[str, ...]] = (
    "rectangle",
    "ellipse",
    "triangle",
    "diamond",
    "pentagon",
    "hexagon",
    "octagon",
    "star",
    "rhombus",
    "rhombus-2",
    "oval",
    "trapezoid",
    "arrow-right",
    "arrow-left",
    "arrow-up",
    "arrow-down",
    "x-box",
    "check-box",
    "heart",
    "cloud",
)
DRAW_KINDS: Final[tuple[str, ...]] = (*GEO_KINDS, "text", "frame", "arrow")
MAX_ITEMS: Final[int] = 50
MAX_TEXT: Final[int] = 5000
# How far from the board's middle, and how big, anything drawn may be.
MAX_COORDINATE: Final[float] = 1_000_000
MAX_SIDE: Final[float] = 20_000

# What each kind of record reads as for an agent, besides the shapes drawn with a geo outline (named after it).
_KIND_OF_TYPE: Final[dict[str, str]] = {
    "text": "text",
    "frame": "frame",
    "arrow": "arrow",
    "line": "line",
    "draw": "drawing",
    "highlight": "highlight",
    "image": "picture",
    "video": "video",
    "bookmark": "link",
    "embed": "link",
    "group": "group",
    "note": "tldraw note",
}
# The order an agent's drawings lie in, all below the sticky notes: frames lowest, arrows on top.
_TIER: Final[dict[str, str]] = {"frame": "1", "image": "2", "geo": "3", "text": "5", "arrow": "7"}
# A tldraw index never ends in 0.
_INDEX_DIGITS: Final[str] = string.digits[1:] + string.ascii_uppercase + string.ascii_lowercase
# The shape the board draws a sticky note as (board.note_shape_id).
_NOTE_SHAPE_ID: Final[re.Pattern[str]] = re.compile(r"shape:note-(\d+)")


class DrawingError(Exception):
    """What an agent asked to draw or erase cannot be done; the message says why, in words for the agent."""


# -- reading the board ---------------------------------------------------------------------------------------------


def text_of(rich_text: Any) -> str:
    """The words of tldraw's rich text (a document of paragraphs), one line per paragraph."""
    if not isinstance(rich_text, dict):
        return ""
    if rich_text.get("type") == "text":
        return str(rich_text.get("text", ""))
    if rich_text.get("type") == "hardBreak":
        return "\n"
    parts = [text_of(child) for child in rich_text.get("content") or []]
    joiner = "\n" if rich_text.get("type") == "doc" else ""
    return joiner.join(parts)


def rich_text(text: str) -> dict[str, Any]:
    """Plain words as tldraw's rich text, a paragraph per line."""
    paragraphs = []
    for line in text.split("\n"):
        paragraphs.append({"type": "paragraph", "content": [{"type": "text", "text": line}]} if line else {"type": "paragraph"})
    return {"type": "doc", "content": paragraphs}


def _page_point(record: dict[str, Any], shapes: dict[str, dict[str, Any]]) -> tuple[float, float]:
    """Where a shape sits on the page: its own place, plus the places of the frames and groups it is inside."""
    x, y = float(record.get("x", 0)), float(record.get("y", 0))
    parent = shapes.get(str(record.get("parentId", "")))
    seen = {record["id"]}
    while parent is not None and parent["id"] not in seen:
        seen.add(parent["id"])
        x, y = x + float(parent.get("x", 0)), y + float(parent.get("y", 0))
        parent = shapes.get(str(parent.get("parentId", "")))
    return x, y


def _terminal(target_id: str) -> dict[str, Any]:
    match = _NOTE_SHAPE_ID.fullmatch(target_id)
    return {"note_id": int(match[1])} if match else {"shape_id": target_id}


def summarize(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every shape drawn on the whiteboard, in plain terms: its id, what kind it is, where it is on the board and how
    big, its words, its colour, who drew it and who last changed it (by name), the agent's name again as added_by when
    an agent drew it, for an arrow what it runs from and to, and for a group
    the owner named, its name, note and the shapes in it."""
    shapes = {record["id"]: record for record in records if record.get("typeName") == "shape"}
    ties: dict[str, dict[str, str]] = {}
    for record in records:
        if record.get("typeName") == "binding" and record.get("type") == "arrow":
            terminal = (record.get("props") or {}).get("terminal")
            if terminal in ("start", "end"):
                ties.setdefault(str(record.get("fromId")), {})[terminal] = str(record.get("toId"))
    summaries = []
    for record in shapes.values():
        props = record.get("props") or {}
        kind = props.get("geo") if record.get("type") == "geo" else _KIND_OF_TYPE.get(str(record.get("type")), str(record.get("type")))
        x, y = _page_point(record, shapes)
        summary: dict[str, Any] = {"id": record["id"], "kind": kind, "x": round(x), "y": round(y)}
        if isinstance(props.get("w"), (int, float)) and isinstance(props.get("h"), (int, float)):
            summary |= {"w": round(props["w"]), "h": round(props["h"])}
        words = props.get("name") if record.get("type") == "frame" else text_of(props.get("richText"))
        if words:
            summary["text"] = words
        if props.get("url"):
            summary["url"] = props["url"]
        if props.get("color"):
            summary["color"] = props["color"]
        if record.get("type") == "arrow":
            tied = ties.get(record["id"], {})
            for terminal in ("start", "end"):
                end = "from" if terminal == "start" else "to"
                if terminal in tied:
                    summary[end] = _terminal(tied[terminal])
                else:
                    point = props.get(terminal) or {}
                    summary[end] = {"x": round(x + float(point.get("x", 0))), "y": round(y + float(point.get("y", 0)))}
        added_by = (record.get("meta") or {}).get("addedBy")
        if added_by:
            summary["added_by"] = added_by
        summary["drawn_by"], summary["changed_by"] = author_names(record)
        group = (record.get("meta") or {}).get("mlemGroup")
        if isinstance(group, dict) and str(group.get("name") or "").strip():
            summary["group_name"] = str(group["name"]).strip()
            if str(group.get("note") or "").strip():
                summary["group_note"] = str(group["note"]).strip()
            if record.get("type") == "group":
                summary["members"] = sorted(child for child, kid in shapes.items() if kid.get("parentId") == record["id"])
        summaries.append(summary)
    summaries.sort(key=lambda summary: (summary["y"], summary["x"]))
    return summaries


# -- who drew each shape, and who last changed it ------------------------------------------------------------------
# mlem keeps both in a shape's meta whenever it is saved, from who saved it: never from what the page or an agent
# sends, so nobody can put someone else's name on their work, or theirs on someone else's.
DRAWN_BY: Final[str] = "drawnBy"
CHANGED_BY: Final[str] = "changedBy"
OWNER_NAME: Final[str] = "the owner"
_AUTHOR_KEYS: Final[tuple[str, ...]] = (DRAWN_BY, CHANGED_BY)


def _meta(record: dict[str, Any]) -> dict[str, Any]:
    meta = record.get("meta")
    return meta if isinstance(meta, dict) else {}


def _without_authors(record: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(record.get("meta"), dict):
        return record
    return record | {"meta": {name: value for name, value in _meta(record).items() if name not in _AUTHOR_KEYS}}


def with_authors(record: dict[str, Any], before: dict[str, Any] | None, by: dict[str, str]) -> dict[str, Any]:
    """``record`` as mlem keeps it, saved by ``by`` (``{key, name, kind}``): a shape new to the board is drawn and
    last changed by them; one already there keeps who drew it, and is last changed by them when anything besides
    these names differs from ``before`` (the shape as kept), else keeps who last changed it. Not a shape: as it is."""
    if record.get("typeName") != "shape":
        return record
    plain = _without_authors(record)
    meta = dict(_meta(plain))
    if before is None:
        meta[DRAWN_BY] = by
        meta[CHANGED_BY] = by
    else:
        kept = _meta(before)
        if kept.get(DRAWN_BY) is not None:
            meta[DRAWN_BY] = kept[DRAWN_BY]
        changed_by = by if plain != _without_authors(before) else kept.get(CHANGED_BY)
        if changed_by is not None:
            meta[CHANGED_BY] = changed_by
    return plain | {"meta": meta}


def _author_name(author: Any) -> str | None:
    if not isinstance(author, dict):
        return None
    if author.get("kind") == "owner":
        return OWNER_NAME
    return str(author.get("name") or "").strip() or None


def author_names(record: dict[str, Any]) -> tuple[str, str]:
    """Who drew a shape and who last changed it, by name ("the owner" for the owner). A shape from before mlem kept
    names was drawn by the agent that drew it (its ``addedBy``), else by the owner, the only person then; and last
    changed by whoever drew it, as far as is known."""
    meta = _meta(record)
    drawn_by = _author_name(meta.get(DRAWN_BY))
    if drawn_by is None:
        added_by = str(meta.get("addedBy") or "").strip()
        drawn_by = added_by if added_by and added_by != "You" else OWNER_NAME
    return drawn_by, _author_name(meta.get(CHANGED_BY)) or drawn_by


# -- drawing -------------------------------------------------------------------------------------------------------


def _new_id(kind: str) -> str:
    return f"{kind}:agent-{secrets.token_urlsafe(12)}"


def _index(tier: str) -> str:
    return "a0" + tier + "".join(secrets.choice(_INDEX_DIGITS) for _ in range(6))


def _number(item: dict[str, Any], name: str, limit: float, is_size: bool = False) -> float:
    value = item.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DrawingError(f"{name} must be a number")
    if is_size and not 0 < value <= limit:
        raise DrawingError(f"{name} must be more than 0 and at most {limit:g}")
    if not -limit <= value <= limit:
        raise DrawingError(f"{name} must be between -{limit:g} and {limit:g}")
    return float(value)


def _choice(item: dict[str, Any], name: str, allowed: tuple[str, ...], default: str) -> str:
    value = item.get(name, default)
    if value not in allowed:
        raise DrawingError(f"{name} must be one of {', '.join(allowed)}")
    return str(value)


def _words(item: dict[str, Any], name: str, is_required: bool = False) -> str:
    value = item.get(name, "")
    if not isinstance(value, str) or len(value) > MAX_TEXT or (is_required and not value.strip()):
        raise DrawingError(f"{name} must be text of at most {MAX_TEXT} characters" + (", not empty" if is_required else ""))
    return value.strip()


def _shape(kind: str, x: float, y: float, props: dict[str, Any], tier: str, added_by: str) -> dict[str, Any]:
    return {
        "x": x,
        "y": y,
        "rotation": 0,
        "isLocked": False,
        "opacity": 1,
        "meta": {"addedBy": added_by},
        "id": _new_id("shape"),
        "type": kind,
        "parentId": PAGE_ID,
        "index": _index(tier),
        "props": props,
        "typeName": "shape",
    }


def _geo(item: dict[str, Any], added_by: str) -> dict[str, Any]:
    color = _choice(item, "color", COLORS, "black")
    props = {
        "w": _number(item, "w", MAX_SIDE, is_size=True),
        "h": _number(item, "h", MAX_SIDE, is_size=True),
        "geo": item["kind"],
        "dash": "draw",
        "growY": 0,
        "url": "",
        "scale": 1,
        "flipX": False,
        "flipY": False,
        "color": color,
        "labelColor": color,
        "fill": _choice(item, "fill", FILLS, "none"),
        "size": _choice(item, "size", SIZES, "m"),
        "font": "draw",
        "align": "middle",
        "verticalAlign": "middle",
        "richText": rich_text(_words(item, "text")),
    }
    return _shape("geo", _number(item, "x", MAX_COORDINATE), _number(item, "y", MAX_COORDINATE), props, _TIER["geo"], added_by)


# Roughly how wide a character of the board's handwriting is at each size, for a text's first width (the board
# measures it exactly once the owner edits it).
_CHARACTER_WIDTH: Final[dict[str, float]] = {"s": 10, "m": 14, "l": 20, "xl": 28}


def _text(item: dict[str, Any], added_by: str) -> dict[str, Any]:
    words = _words(item, "text", is_required=True)
    size = _choice(item, "size", SIZES, "m")
    longest = max(len(line) for line in words.split("\n"))
    props = {
        "color": _choice(item, "color", COLORS, "black"),
        "size": size,
        "w": max(8.0, longest * _CHARACTER_WIDTH[size]),
        "font": "draw",
        "textAlign": "start",
        "autoSize": True,
        "scale": 1,
        "richText": rich_text(words),
    }
    return _shape("text", _number(item, "x", MAX_COORDINATE), _number(item, "y", MAX_COORDINATE), props, _TIER["text"], added_by)


def _frame(item: dict[str, Any], added_by: str) -> dict[str, Any]:
    props = {
        "w": _number(item, "w", MAX_SIDE, is_size=True),
        "h": _number(item, "h", MAX_SIDE, is_size=True),
        "name": _words(item, "text"),
        "color": _choice(item, "color", COLORS, "black"),
    }
    return _shape("frame", _number(item, "x", MAX_COORDINATE), _number(item, "y", MAX_COORDINATE), props, _TIER["frame"], added_by)


NoteSpot = Callable[[int], tuple[int, int] | None]


def _end_point(
    end: Any, name: str, note_spot: NoteSpot, shapes: dict[str, dict[str, Any]]
) -> tuple[tuple[float, float], str | None]:
    """Where an arrow's end is, and the shape it is tied to (a note or a drawn shape), if any."""
    if not isinstance(end, dict):
        raise DrawingError(f"{name} must be an object: {{note_id}}, {{shape_id}}, or {{x, y}}")
    if end.get("note_id") is not None:
        note_id = end["note_id"]
        spot = note_spot(note_id) if isinstance(note_id, int) and not isinstance(note_id, bool) else None
        if spot is None:
            raise DrawingError(f"{name}: there is no sticky note {note_id}")
        return (spot[0] + NOTE_WIDTH / 2, spot[1] + NOTE_HEIGHT / 2), note_shape_id(note_id)
    if end.get("shape_id") is not None:
        target = shapes.get(str(end["shape_id"]))
        if target is None or target.get("type") == "arrow":
            raise DrawingError(f"{name}: there is no shape {end['shape_id']} to tie an arrow to")
        x, y = _page_point(target, shapes)
        props = target.get("props") or {}
        w, h = props.get("w"), props.get("h")
        if isinstance(w, (int, float)) and isinstance(h, (int, float)):
            x, y = x + w / 2, y + h / 2
        return (x, y), target["id"]
    return (_number(end, "x", MAX_COORDINATE), _number(end, "y", MAX_COORDINATE)), None


def _arrow(
    item: dict[str, Any], added_by: str, note_spot: NoteSpot, shapes: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    start, start_tie = _end_point(item.get("from"), "from", note_spot, shapes)
    end, end_tie = _end_point(item.get("to"), "to", note_spot, shapes)
    if start_tie is not None and start_tie == end_tie:
        raise DrawingError("An arrow cannot run from a shape to itself")
    color = _choice(item, "color", COLORS, "black")
    props = {
        "kind": "arc",
        "elbowMidPoint": 0.5,
        "dash": "draw",
        "size": _choice(item, "size", SIZES, "m"),
        "fill": "none",
        "color": color,
        "labelColor": color,
        "bend": 0,
        "start": {"x": 0, "y": 0},
        "end": {"x": end[0] - start[0], "y": end[1] - start[1]},
        "arrowheadStart": "none",
        "arrowheadEnd": "arrow",
        "richText": rich_text(_words(item, "text")),
        "labelPosition": 0.5,
        "font": "draw",
        "scale": 1,
    }
    arrow = _shape("arrow", start[0], start[1], props, _TIER["arrow"], added_by)
    records = [arrow]
    for terminal, tie in (("start", start_tie), ("end", end_tie)):
        if tie is not None:
            records.append(
                {
                    "meta": {},
                    "id": _new_id("binding"),
                    "type": "arrow",
                    "fromId": arrow["id"],
                    "toId": tie,
                    "props": {
                        "isPrecise": False,
                        "isExact": False,
                        "normalizedAnchor": {"x": 0.5, "y": 0.5},
                        "snap": "none",
                        "terminal": terminal,
                    },
                    "typeName": "binding",
                }
            )
    return records


def draw(
    items: Any, added_by: str, note_spot: NoteSpot, drawn: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """The records for what an agent asked to draw, and the ids of the shapes they make, in the order asked.

    ``note_spot`` gives a sticky note's top-left corner (None for no such note); ``drawn`` is what is on the whiteboard
    now, which an arrow may be tied to. An arrow may also be tied to a shape drawn earlier in the same call, named by
    its place in ``items`` as ``{"item": <index>}``. Nothing is drawn when any item cannot be.
    """
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise DrawingError(f"items must be a list of 1 to {MAX_ITEMS} things to draw")
    shapes = {record["id"]: record for record in drawn if record.get("typeName") == "shape"}
    records: list[dict[str, Any]] = []
    ids: list[str] = []
    for position, item in enumerate(items):
        if not isinstance(item, dict) or item.get("kind") not in DRAW_KINDS:
            raise DrawingError(f"items[{position}]: kind must be one of {', '.join(DRAW_KINDS)}")
        try:
            if item["kind"] == "arrow":
                ends = {end: _earlier_item(item.get(end), ids) for end in ("from", "to")}
                made = _arrow(item | ends, added_by, note_spot, shapes)
            elif item["kind"] == "text":
                made = [_text(item, added_by)]
            elif item["kind"] == "frame":
                made = [_frame(item, added_by)]
            else:
                made = [_geo(item, added_by)]
        except DrawingError as error:
            raise DrawingError(f"items[{position}] ({item['kind']}): {error}") from error
        shapes |= {record["id"]: record for record in made if record["typeName"] == "shape"}
        records.extend(made)
        ids.append(made[0]["id"])
    return _into_frames(records, drawn), ids


def _bounds(record: dict[str, Any]) -> tuple[float, float, float, float] | None:
    """A shape's left, top, right and bottom on the page (a text's bottom is its top: its height is the board's to
    measure); None for an arrow."""
    if record.get("type") == "arrow":
        return None
    props = record.get("props") or {}
    x, y = float(record["x"]), float(record["y"])
    w = float(props.get("w", 0))
    h = float(props.get("h", 0)) if record.get("type") != "text" else 0.0
    return x, y, x + w, y + h


def _area(record: dict[str, Any]) -> float:
    props = record.get("props") or {}
    return float(props.get("w", 0)) * float(props.get("h", 0))


def _into_frames(records: list[dict[str, Any]], drawn: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Put each shape or text drawn inside a frame, one drawn in the same call or one already on the board, into that
    frame (the smallest, when frames nest), placed relative to it, so the frame takes them along when it moves and a
    picture of the frame shows them."""
    shapes = {record["id"]: record for record in drawn or [] if record.get("typeName") == "shape"}
    # Each frame with its left and top on the page: a frame drawn now is on the page itself; one on the board may be
    # inside another.
    frames: list[tuple[dict[str, Any], float, float]] = [
        (record, float(record["x"]), float(record["y"])) for record in records if record.get("type") == "frame"
    ]
    frames += [(record, *_page_point(record, shapes)) for record in shapes.values() if record.get("type") == "frame"]
    if not frames:
        return records
    placed = []
    for record in records:
        bounds = _bounds(record) if record.get("typeName") == "shape" and record.get("parentId") == PAGE_ID else None
        holders = []
        for frame, frame_x, frame_y in frames:
            if frame is record or bounds is None:
                continue
            props = frame.get("props") or {}
            left, top = frame_x, frame_y
            right, bottom = (left + float(props.get("w", 0)), top + float(props.get("h", 0)))
            is_inside = left <= bounds[0] and top <= bounds[1] and bounds[2] <= right and bounds[3] <= bottom
            # A frame goes into another only when smaller, so two frames never hold each other.
            if is_inside and (record.get("type") != "frame" or _area(record) < _area(frame)):
                holders.append((frame, frame_x, frame_y))
        if not holders:
            placed.append(record)
            continue
        holder, holder_x, holder_y = min(holders, key=lambda held: _area(held[0]))
        placed.append(record | {"parentId": holder["id"], "x": record["x"] - holder_x, "y": record["y"] - holder_y})
    return placed


def _earlier_item(end: Any, ids: list[str]) -> Any:
    """An arrow end naming a shape drawn earlier in the same call (``{"item": 0}``), as its shape id."""
    if not isinstance(end, dict) or end.get("item") is None:
        return end
    position = end["item"]
    if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position < len(ids):
        raise DrawingError("item must name an earlier item of this call by its place in items (0 for the first)")
    return {"shape_id": ids[position]}


def erase(shape_ids: Any, drawn: list[dict[str, Any]]) -> list[str]:
    """The ids of the records to let go of to erase these shapes: each shape, what is inside it (a frame's or a
    group's shapes), the arrows' ties to any of them, and a picture no shape left shows."""
    if not isinstance(shape_ids, list) or not shape_ids or not all(isinstance(shape_id, str) for shape_id in shape_ids):
        raise DrawingError("shape_ids must be a list of the ids of drawn shapes")
    by_id = {record["id"]: record for record in drawn}
    for shape_id in shape_ids:
        record = by_id.get(shape_id)
        if record is None or record.get("typeName") != "shape":
            if _NOTE_SHAPE_ID.fullmatch(shape_id):
                raise DrawingError(f"{shape_id} is a sticky note: delete it with delete_sticky_note")
            raise DrawingError(f"There is no drawn shape {shape_id}")
    erased = set(shape_ids)
    is_growing = True
    while is_growing:
        inside = {
            record["id"]
            for record in drawn
            if record.get("typeName") == "shape" and record.get("parentId") in erased and record["id"] not in erased
        }
        erased |= inside
        is_growing = bool(inside)
    ties = {
        record["id"]
        for record in drawn
        if record.get("typeName") == "binding" and (record.get("fromId") in erased or record.get("toId") in erased)
    }
    shown = {
        (record.get("props") or {}).get("assetId")
        for record in drawn
        if record.get("typeName") == "shape" and record["id"] not in erased
    }
    pictures = {
        str((by_id[shape_id].get("props") or {}).get("assetId"))
        for shape_id in erased
        if (by_id[shape_id].get("props") or {}).get("assetId")
    }
    return sorted(erased | ties | {asset for asset in pictures if asset in by_id and asset not in shown})


# -- changing what is drawn, in place ----------------------------------------------------------------------------------

CHANGEABLE: Final[tuple[str, ...]] = ("kind", "color", "fill", "size", "text", "x", "y", "w", "h")
# The style a group passes on to the shapes in it.
_GROUP_STYLE: Final[tuple[str, ...]] = ("kind", "color", "fill", "size")


def _restyled_props(record: dict[str, Any], style: dict[str, Any], is_lenient: bool) -> dict[str, Any]:
    """A shape's props with ``style`` (kind, color, fill, size, text, w, h) applied. What the shape has no part for is
    refused, or with ``is_lenient`` (a group passing a style on to its shapes) left as it is."""
    props = dict(record.get("props") or {})
    kind = record.get("type")

    def refuse(what: str) -> None:
        if not is_lenient:
            raise DrawingError(what)

    for name in style:
        if name == "kind":
            if kind != "geo":
                refuse(
                    "only a shape's outline changes kind (rectangle, ellipse, triangle...): redraw anything else "
                    "with draw_on_whiteboard and replaces"
                )
                continue
            props["geo"] = _choice(style, "kind", GEO_KINDS, "")
        elif name in ("color", "fill", "size"):
            if name not in props:
                refuse(f"a {_KIND_OF_TYPE.get(str(kind), str(kind))} has no {name}")
                continue
            allowed = {"color": COLORS, "fill": FILLS, "size": SIZES}[name]
            props[name] = _choice(style, name, allowed, "")
            if name == "color" and "labelColor" in props:
                props["labelColor"] = props["color"]
        elif name == "text":
            words = _words(style, "text")
            if kind == "frame":
                props["name"] = words
            elif "richText" in props:
                if kind == "text" and not words:
                    refuse("a text cannot be empty: erase it instead")
                    continue
                props["richText"] = rich_text(words)
            else:
                refuse(f"a {_KIND_OF_TYPE.get(str(kind), str(kind))} has no words")
        elif name in ("w", "h"):
            if name not in props or kind in ("text", "arrow"):
                refuse(f"a {_KIND_OF_TYPE.get(str(kind), str(kind))} is not sized by w and h")
                continue
            props[name] = _number(style, name, MAX_SIDE, is_size=True)
    if kind == "text" and props.get("autoSize") and ("text" in style or "size" in style):
        longest = max(len(line) for line in text_of(props.get("richText")).split("\n"))
        props["w"] = max(8.0, longest * _CHARACTER_WIDTH.get(str(props.get("size")), _CHARACTER_WIDTH["m"]))
    return props


def _members(group_id: str, shapes: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The shapes directly in a group (or a frame), in their drawing order."""
    return sorted(
        (record for record in shapes.values() if record.get("parentId") == group_id),
        key=lambda record: str(record.get("index")),
    )


def _changed(record: dict[str, Any], item: dict[str, Any], shapes: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The records one change makes: the shape moved and restyled, or for a group, the group moved and the style passed
    on to every shape in it (in groups inside it too)."""
    moved = dict(record)
    if "x" in item or "y" in item:
        if "x" not in item or "y" not in item:
            raise DrawingError("give x and y together: the new top-left corner on the board")
        parent = shapes.get(str(record.get("parentId")))
        parent_x, parent_y = _page_point(parent, shapes) if parent is not None else (0.0, 0.0)
        moved |= {
            "x": _number(item, "x", MAX_COORDINATE) - parent_x,
            "y": _number(item, "y", MAX_COORDINATE) - parent_y,
        }
    style = {name: value for name, value in item.items() if name in CHANGEABLE and name not in ("x", "y")}
    if record.get("type") != "group":
        return [moved | {"props": _restyled_props(record, style, is_lenient=False)}] if style else [moved]
    if set(style) - set(_GROUP_STYLE):
        raise DrawingError(
            "a group passes on only kind, color, fill and size: change its shapes' words and sizes one by one"
        )
    changed = [moved] if moved != record else []
    pending = _members(record["id"], shapes)
    while pending:
        member = pending.pop(0)
        if member.get("type") == "group":
            pending.extend(_members(member["id"], shapes))
            continue
        props = _restyled_props(member, style, is_lenient=True)
        if props != member.get("props"):
            changed.append(member | {"props": props})
    return changed


def change(items: Any, drawn: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The records to put to change drawn shapes in place, keeping their ids, so a shape stays in its group and frame
    and the arrows tied to it stay tied. Each item names a shape (``shape_id``) and what to change: a shape's outline
    (``kind``), ``color``, ``fill``, ``size``, words (``text``), size (``w``, ``h``) or top-left corner on the board
    (``x`` and ``y``). A group's id passes kind, color, fill and size on to every shape in it, and moves it whole.
    Nothing changes when any item cannot."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise DrawingError(f"items must be a list of 1 to {MAX_ITEMS} changes")
    shapes = {record["id"]: record for record in drawn if record.get("typeName") == "shape"}
    changed: dict[str, dict[str, Any]] = {}
    for position, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("shape_id"), str):
            raise DrawingError(f"items[{position}]: each change names a drawn shape by its shape_id")
        shape_id = item["shape_id"]
        if shape_id not in shapes:
            if _NOTE_SHAPE_ID.fullmatch(shape_id):
                raise DrawingError(f"items[{position}]: {shape_id} is a sticky note: change it with edit_sticky_note")
            raise DrawingError(f"items[{position}]: there is no drawn shape {shape_id}")
        unknown = sorted(set(item) - {"shape_id", *CHANGEABLE})
        if unknown:
            raise DrawingError(
                f"items[{position}]: {', '.join(unknown)} cannot be changed (only {', '.join(CHANGEABLE)})"
            )
        if len(item) == 1:
            raise DrawingError(f"items[{position}]: say what to change ({', '.join(CHANGEABLE)})")
        current = shapes | changed
        try:
            for record in _changed(current[shape_id], item, current):
                changed[record["id"]] = record
        except DrawingError as error:
            raise DrawingError(f"items[{position}] ({shape_id}): {error}") from error
    return list(changed.values())


# -- named groups: shapes the owner, or an agent, put together under a name and a note -------------------------------

GROUP_META: Final[str] = "mlemGroup"
MAX_GROUP_NAME: Final[int] = 60
MAX_GROUP_NOTE: Final[int] = 1000


def _group_meta(record: dict[str, Any]) -> dict[str, Any] | None:
    group = (record.get("meta") or {}).get(GROUP_META)
    return group if isinstance(group, dict) and str(group.get("name") or "").strip() else None


def _group_name_of(record: dict[str, Any]) -> str | None:
    meta = _group_meta(record)
    return str(meta["name"]) if meta is not None else None


def _named_group(name: str, shapes: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The shape carrying a group's name (a tldraw group, or one shape named on its own), matched without case."""
    wanted = name.strip().casefold()
    for record in shapes.values():
        meta = _group_meta(record)
        if meta is not None and str(meta["name"]).strip().casefold() == wanted:
            return record
    return None


def _piece_of(record: dict[str, Any], shapes: dict[str, dict[str, Any]]) -> str | None:
    """The id of the frame (a piece, in the owner's words) a shape is in, the innermost; None for one on the page."""
    return next((found for found in _ancestors(record, shapes) if shapes[found].get("type") == "frame"), None)


def _named_group_in(name: str, piece: str | None, shapes: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The shape carrying a group's name in this piece (None: on the page itself). A name stands for a group within
    one piece: two screens may each have their own "Header", and what is drawn on one never joins the other's."""
    in_piece = {record_id: record for record_id, record in shapes.items() if _piece_of(record, shapes) == piece}
    return _named_group(name, in_piece)


def _group_name(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_GROUP_NAME:
        raise DrawingError(f"{what} must be a group's name: text of 1 to {MAX_GROUP_NAME} characters")
    return value.strip()


def _group_note(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value.strip()) > MAX_GROUP_NOTE:
        raise DrawingError(f"group_note must be text of at most {MAX_GROUP_NOTE} characters")
    return value.strip()


def _with_meta(record: dict[str, Any], group: dict[str, Any] | None) -> dict[str, Any]:
    meta = {name: value for name, value in (record.get("meta") or {}).items() if name != GROUP_META}
    if group is not None:
        meta[GROUP_META] = group
    return record | {"meta": meta}


def _ancestors(record: dict[str, Any], shapes: dict[str, dict[str, Any]]) -> list[str]:
    found: list[str] = []
    parent = shapes.get(str(record.get("parentId")))
    while parent is not None and parent["id"] not in found:
        found.append(parent["id"])
        parent = shapes.get(str(parent.get("parentId")))
    return found


def _new_group(
    members: list[dict[str, Any]], meta: dict[str, Any], shapes: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """A tldraw group of these shapes, carrying ``meta`` as its name and note, as the board makes one: in the shapes'
    frame (or on the page when they are in different places), at their top-left, each shape placed relative to it."""
    member_ids = {record["id"] for record in members}
    for record in members:
        inside = member_ids.intersection(_ancestors(record, shapes))
        if inside:
            raise DrawingError(f"{record['id']} is inside {sorted(inside)[0]}, which is in the group already")
    parents = {str(record.get("parentId")) for record in members}
    parent_id = parents.pop() if len(parents) == 1 else PAGE_ID
    parent = shapes.get(parent_id)
    parent_x, parent_y = _page_point(parent, shapes) if parent is not None else (0.0, 0.0)
    points = {record["id"]: _page_point(record, shapes) for record in members}
    left, top = (min(point[0] for point in points.values()), min(point[1] for point in points.values()))
    group = {
        "x": left - parent_x,
        "y": top - parent_y,
        "rotation": 0,
        "isLocked": False,
        "opacity": 1,
        "meta": {GROUP_META: meta},
        "id": _new_id("shape"),
        "type": "group",
        "parentId": parent_id,
        "index": max(str(record["index"]) for record in members),
        "props": {},
        "typeName": "shape",
    }
    moved = [
        record | {"parentId": group["id"], "x": points[record["id"]][0] - left, "y": points[record["id"]][1] - top}
        for record in members
    ]
    return [group, *moved]


def _join(
    holder: dict[str, Any], members: list[dict[str, Any]], shapes: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Records that put these shapes in a named group: into it, when it is a tldraw group; with it into a new tldraw
    group that takes its name, when it is one shape named on its own. The holder of the name comes first."""
    meta = _group_meta(holder) or {}
    joining = [record for record in members if record["id"] != holder["id"] and record.get("parentId") != holder["id"]]
    if not joining:
        return [holder]
    if holder.get("type") != "group":
        return _new_group([_with_meta(holder, None), *joining], meta | {"made": True}, shapes)
    for record in joining:
        if holder["id"] in _ancestors(record, shapes):
            continue
        if record["id"] in _ancestors(holder, shapes):
            raise DrawingError(f"{record['id']} holds the group itself and cannot go in it")
    holder_x, holder_y = _page_point(holder, shapes)
    moved = []
    for record in joining:
        x, y = _page_point(record, shapes)
        moved.append(record | {"parentId": holder["id"], "x": x - holder_x, "y": y - holder_y})
    return [holder, *moved]


def _form(
    name: str, note: str, members: list[dict[str, Any]], added_by: str, shapes: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Records that make a new named group of these shapes: one shape carries the name itself; several become a
    tldraw group that does. The holder of the name comes first."""
    if len(members) == 1:
        return [_with_meta(members[0], {"name": name, "note": note, "made": False, "addedBy": added_by})]
    return _new_group(members, {"name": name, "note": note, "made": True, "addedBy": added_by}, shapes)


def _shapes_named(shape_ids: Any, shapes: dict[str, dict[str, Any]], what: str) -> list[dict[str, Any]]:
    if not isinstance(shape_ids, list) or not all(isinstance(shape_id, str) for shape_id in shape_ids):
        raise DrawingError(f"{what} must be a list of the ids of drawn shapes")
    found = []
    for shape_id in dict.fromkeys(shape_ids):
        if shape_id not in shapes:
            if _NOTE_SHAPE_ID.fullmatch(shape_id):
                raise DrawingError(f"{shape_id} is a sticky note: sticky notes cannot go in a group")
            raise DrawingError(f"There is no drawn shape {shape_id}")
        found.append(shapes[shape_id])
    return found


def merge(*batches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Records from several steps as one batch to put: a later step's form of a record wins, in first-seen order."""
    merged: dict[str, dict[str, Any]] = {}
    for batch in batches:
        for record in batch:
            merged[record["id"]] = record
    return list(merged.values())


def name_group(
    shape_ids: Any, name: Any, note: Any, rename_to: Any, added_by: str, drawn: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], str]:
    """The records to put to name a group, and the id of the shape carrying its name. With a name not on the board,
    ``shape_ids`` become a new group of that name (one shape carries the name itself; several become a tldraw group).
    With a group's name, ``shape_ids`` join it, and ``note`` and ``rename_to`` change its note and its name."""
    shapes = {record["id"]: record for record in drawn if record.get("typeName") == "shape"}
    named = _group_name(name, "name")
    new_note = _group_note(note)
    new_name = _group_name(rename_to, "rename_to") if rename_to is not None else None
    members = _shapes_named(shape_ids if shape_ids is not None else [], shapes, "shape_ids")
    # Shapes given join the group of that name in their own piece; with none given, the name is looked up anywhere.
    piece = _piece_of(members[0], shapes) if members else None
    existing = _named_group_in(named, piece, shapes) if members else _named_group(named, shapes)
    if new_name is not None:
        anchor = existing if existing is not None else members[0] if members else None
        clash = _named_group_in(new_name, _piece_of(anchor, shapes), shapes) if anchor else None
        if clash is not None and clash is not existing:
            raise DrawingError(f'There is a group named "{new_name}" already')
    if existing is None:
        if not members:
            raise DrawingError(f'There is no group named "{named}": give shape_ids to make it')
        records = _form(new_name or named, new_note or "", members, added_by, shapes)
        return records, records[0]["id"]
    records = _join(existing, members, shapes)
    holder = records[0]
    meta = dict(_group_meta(holder) or {})
    if new_name is not None:
        meta["name"] = new_name
    if new_note is not None:
        meta["note"] = new_note
    records[0] = _with_meta(holder, meta)
    return records, holder["id"]


def settle_groups(
    gone: list[str], put: list[dict[str, Any]], drawn: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """What erasing ``gone`` (and putting ``put``) leaves of the board's groups, settled as the board would settle them,
    keeping names where it can: a group left with one shape gives that shape its name and note and steps away; one
    left with none goes. Gives the records to put, the ids to let go of too, and the names of groups that ended."""
    before = {record["id"]: record for record in drawn if record.get("typeName") == "shape"}
    shapes = before | {record["id"]: record for record in put if record.get("typeName") == "shape"}
    gone_ids = set(gone)
    for record_id in gone_ids:
        shapes.pop(record_id, None)
    # Only the groups something left: those the erased shapes were in, and those a moved shape came out of.
    touched = {str(before[record_id].get("parentId")) for record_id in gone_ids if record_id in before}
    touched |= {
        str(before[record["id"]].get("parentId"))
        for record in put
        if record["id"] in before and before[record["id"]].get("parentId") != record.get("parentId")
    }
    settled: list[dict[str, Any]] = []
    released: list[str] = []
    ended: list[str] = []
    for record in drawn:
        name = _group_name_of(record) if record["id"] in gone_ids and record.get("typeName") == "shape" else None
        if name is not None:
            ended.append(name)
    for group in [record for record in shapes.values() if record.get("type") == "group" and record["id"] in touched]:
        left = _members(group["id"], shapes)
        if len(left) >= 2:
            continue
        meta = _group_meta(group)
        released.append(group["id"])
        if not left:
            if meta is not None:
                ended.append(str(meta["name"]))
            continue
        only = left[0]
        x, y = _page_point(only, shapes)
        parent = shapes.get(str(group.get("parentId")))
        parent_x, parent_y = _page_point(parent, shapes) if parent is not None else (0.0, 0.0)
        kept = only | {"parentId": group["parentId"], "x": x - parent_x, "y": y - parent_y, "index": group["index"]}
        if meta is not None and _group_meta(only) is None:
            kept = _with_meta(kept, meta | {"made": False})
        settled.append(kept)
    return settled, released, ended


def place(
    put: list[dict[str, Any]],
    ids: list[str],
    replaces: Any,
    group: Any,
    group_note: Any,
    added_by: str,
    drawn: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Where newly drawn shapes (``put``, the shapes ``ids``) go among what is there: in place of the shapes
    ``replaces`` names (erased in the same change; the new shapes join their group, take over a name one of them
    carried, and take over the arrows tied to them when as many shapes replace as are replaced), and into the group
    named ``group`` (made when there is none; arrows drawn stay outside it). Gives the records to put, the ids to let
    go of, and what became of groups (``group``: its name and holder's id; ``ended``: names of groups gone)."""
    shapes = {record["id"]: record for record in drawn if record.get("typeName") == "shape"}
    new = {record["id"]: record for record in put if record.get("typeName") == "shape"}
    joining = [new[shape_id] for shape_id in ids if shape_id in new and new[shape_id].get("type") != "arrow"]
    gone: list[str] = []
    rebound: list[dict[str, Any]] = []
    target_name: str | None = None
    target_note = _group_note(group_note)
    holder_to_join: dict[str, Any] | None = None
    if replaces is not None:
        replaced = _shapes_named(replaces, shapes, "replaces")
        if not replaced:
            raise DrawingError("replaces must name at least one drawn shape")
        gone = erase([record["id"] for record in replaced], drawn)
        first = replaced[0]
        meta = _group_meta(first)
        parent = shapes.get(str(first.get("parentId")))
        if meta is not None:
            # The replaced shape carried the name (a shape named on its own, or a whole group): the new shapes take it.
            target_name, target_note = (
                str(meta["name"]),
                target_note if target_note is not None else str(meta.get("note") or ""),
            )
        elif parent is not None and parent.get("type") == "group" and parent["id"] not in gone:
            holder_to_join = parent
        # One for one: arrows tied to a replaced shape are tied to the shape that replaces it.
        if len(replaced) == len(joining):
            swap = {old["id"]: fresh["id"] for old, fresh in zip(replaced, joining)}
            for record in drawn:
                if (
                    record.get("typeName") == "binding"
                    and record.get("toId") in swap
                    and record.get("fromId") not in gone
                ):
                    rebound.append(record | {"toId": swap[record["toId"]]})
            kept_ties = {record["id"] for record in rebound}
            gone = [record_id for record_id in gone if record_id not in kept_ties]
    if group is not None:
        target_name, holder_to_join = _group_name(group, "group"), None
    result: dict[str, Any] = {}
    grouped: list[dict[str, Any]] = []
    remaining = {shape_id: record for shape_id, record in (shapes | new).items() if shape_id not in gone}
    if joining and target_name is not None:
        existing = _named_group_in(target_name, _piece_of(joining[0], remaining), remaining)
        if existing is None:
            grouped = _form(target_name, target_note or "", joining, added_by, remaining)
        else:
            grouped = _join(existing, joining, remaining)
            if target_note is not None:
                grouped[0] = _with_meta(grouped[0], (_group_meta(grouped[0]) or {}) | {"note": target_note})
        result["group"] = {
            "name": str((_group_meta(grouped[0]) or {}).get("name", target_name)),
            "id": grouped[0]["id"],
        }
    elif joining and holder_to_join is not None:
        grouped = _join(holder_to_join, joining, remaining)
        meta = _group_meta(grouped[0])
        result["group"] = {"name": str(meta["name"]) if meta else None, "id": grouped[0]["id"]}
    records = merge(put, rebound, grouped)
    settled, released, ended = settle_groups(gone, records, drawn)
    records = merge(records, settled)
    if result.get("group") and result["group"]["id"] in released:
        # The group was left with one shape, which carries its name now.
        carrier = next((record for record in settled if _group_name_of(record) is not None), None)
        if carrier is not None:
            result["group"] = {"name": _group_name_of(carrier), "id": carrier["id"]}
    if ended:
        kept_names = {name.casefold() for record in records if (name := _group_name_of(record)) is not None}
        ended = [name for name in ended if name.casefold() not in kept_names]
        if ended:
            result["ended"] = ended
    return records, [*gone, *released], result


# -- pictures from outside (screenshots of a clickable mock, from etch) ----------------------------------------------

# How a frame of pictures is laid out: the pictures shown at most this tall, this far apart and from the frame's edge,
# with room under each for its caption; and how far from the frame it is put near.
PICTURE_SHOWN_HEIGHT: Final[float] = 640
PICTURE_GAP: Final[float] = 40
PICTURE_PADDING: Final[float] = 40
PICTURE_CAPTION_ROOM: Final[float] = 56
PICTURE_FRAME_DISTANCE: Final[float] = 120
MAX_PICTURES: Final[int] = 12


class BoardPicture(FrozenModel):
    """One picture to put on the whiteboard: a PNG (its bytes as a data URL), its size in pixels, and its caption."""

    data_url: str
    width: int
    height: int
    file_size: int
    caption: str


def _page_bounds(record: dict[str, Any], shapes: dict[str, dict[str, Any]]) -> tuple[float, float, float, float] | None:
    props = record.get("props") or {}
    if record.get("type") == "arrow" or not isinstance(props.get("w"), (int, float)):
        return None
    x, y = _page_point(record, shapes)
    raw_height = props.get("h")
    height = float(raw_height) if isinstance(raw_height, (int, float)) else 40.0
    return x, y, x + float(props["w"]), y + height


def _is_free(spot: tuple[float, float, float, float], taken: list[tuple[float, float, float, float]]) -> bool:
    left, top, right, bottom = spot
    return all(right <= other[0] or other[2] <= left or bottom <= other[1] or other[3] <= top for other in taken)


def picture_frame(
    title: str,
    pictures: list[BoardPicture],
    near_frame_id: str | None,
    drawn: list[dict[str, Any]],
    note_spots: list[tuple[int, int]],
    added_by: str,
) -> tuple[list[dict[str, Any]], list[str], str]:
    """The records for a frame named ``title`` holding ``pictures`` in a row (each with its caption under it), the ids
    of the records to let go of (an earlier frame of the same name, with what is in it), and the new frame's id.

    The frame takes the place of an earlier one of the same name; else it goes below the frame ``near_frame_id`` (or,
    when that is taken, beside it, else further down), or with no such frame to the right of everything drawn.
    """
    if not 1 <= len(pictures) <= MAX_PICTURES:
        raise DrawingError(f"pictures must hold 1 to {MAX_PICTURES} pictures")
    shapes = {record["id"]: record for record in drawn if record.get("typeName") == "shape"}
    earlier = [
        record
        for record in shapes.values()
        if record.get("type") == "frame" and (record.get("props") or {}).get("name") == title
    ]
    gone = erase([record["id"] for record in earlier], drawn) if earlier else []
    sizes = []
    for picture in pictures:
        scale = min(1.0, PICTURE_SHOWN_HEIGHT / picture.height)
        sizes.append((round(picture.width * scale), round(picture.height * scale)))
    has_captions = any(picture.caption for picture in pictures)
    width = sum(w for w, _ in sizes) + PICTURE_GAP * (len(sizes) - 1) + 2 * PICTURE_PADDING
    height = max(h for _, h in sizes) + 2 * PICTURE_PADDING + (PICTURE_CAPTION_ROOM if has_captions else 0)
    left_behind = set(gone)
    taken = [
        bounds
        for record in shapes.values()
        if record["id"] not in left_behind and record.get("parentId") == PAGE_ID
        for bounds in [_page_bounds(record, shapes)]
        if bounds is not None
    ] + [(x, y, x + NOTE_WIDTH, y + NOTE_HEIGHT) for x, y in note_spots]
    near = shapes.get(near_frame_id or "")
    if earlier:
        x, y = _page_point(earlier[0], shapes)
    elif near is not None:
        near_left, near_top, near_right, near_bottom = _page_bounds(near, shapes) or (0.0, 0.0, 0.0, 0.0)
        below = (near_left, near_bottom + PICTURE_FRAME_DISTANCE)
        beside = (near_right + PICTURE_FRAME_DISTANCE, near_top)
        x, y = below
        if not _is_free((*below, below[0] + width, below[1] + height), taken):
            if _is_free((*beside, beside[0] + width, beside[1] + height), taken):
                x, y = beside
            else:
                while not _is_free((x, y, x + width, y + height), taken):
                    y += PICTURE_FRAME_DISTANCE
    elif taken:
        x, y = max(bounds[2] for bounds in taken) + PICTURE_FRAME_DISTANCE, min(bounds[1] for bounds in taken)
    else:
        x, y = 0.0, 0.0
    frame = _frame({"x": x, "y": y, "w": width, "h": height, "text": title}, added_by)
    records = [frame]
    left = PICTURE_PADDING
    for picture, (w, h) in zip(pictures, sizes):
        asset_id = f"asset:agent-{secrets.token_urlsafe(12)}"
        records.append(
            {
                "id": asset_id,
                "type": "image",
                "typeName": "asset",
                "props": {
                    "name": f"{(picture.caption or title)[:80]}.png",
                    "src": picture.data_url,
                    "w": picture.width,
                    "h": picture.height,
                    "fileSize": picture.file_size,
                    "mimeType": "image/png",
                    "isAnimated": False,
                },
                "meta": {"addedBy": added_by},
            }
        )
        image = _shape(
            "image",
            left,
            PICTURE_PADDING,
            {
                "w": float(w),
                "h": float(h),
                "assetId": asset_id,
                "playing": True,
                "url": "",
                "crop": None,
                "flipX": False,
                "flipY": False,
                "altText": picture.caption,
            },
            _TIER["image"],
            added_by,
        )
        records.append(image | {"parentId": frame["id"]})
        if picture.caption:
            caption = _text({"x": left, "y": PICTURE_PADDING + h + 12, "text": picture.caption, "size": "s"}, added_by)
            records.append(caption | {"parentId": frame["id"]})
        left += w + PICTURE_GAP
    return records, gone, frame["id"]
