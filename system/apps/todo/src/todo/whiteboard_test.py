"""The whiteboard in an agent's terms: records tldraw itself wrote read back plainly, and what an agent draws made in
the same form tldraw writes, under the notes, tied to what it names, and erased with what hangs on it."""

import json
from pathlib import Path
from typing import Any

import pytest

from todo import whiteboard

_HERE = Path(__file__).parent
# Records the real board (tldraw 5.6.0) wrote: a rectangle with words, an ellipse, text, a frame, a line, and an arrow
# tied from note 1 to note 2.
_REAL = json.loads((_HERE / "testdata" / "tldraw_records.json").read_text())
REAL_RECORDS: list[dict[str, Any]] = _REAL["records"]
NOTES = {1: (0, 0), 2: (448, 0), 3: (0, 448)}


def _real(record_id: str) -> dict[str, Any]:
    return next(record for record in REAL_RECORDS if record["id"] == record_id)


def _kind_of(value: Any) -> str:
    return "number" if isinstance(value, (int, float)) and not isinstance(value, bool) else type(value).__name__


def _shape(records: list[dict[str, Any]]) -> dict[str, Any]:
    return next(record for record in records if record["typeName"] == "shape")


def test_the_forms_are_the_boards_own_tldraw() -> None:
    package = json.loads((_HERE.parents[1] / "frontend" / "package.json").read_text())
    assert package["dependencies"]["tldraw"] == whiteboard.TLDRAW_VERSION == _REAL["tldraw"]


def test_what_tldraw_drew_reads_back_plainly() -> None:
    by_id = {summary["id"]: summary for summary in whiteboard.summarize(REAL_RECORDS)}

    assert by_id["shape:t-rect"] == {"id": "shape:t-rect", "kind": "rectangle", "x": 100, "y": 100, "w": 300, "h": 120, "text": "Box", "color": "black", "drawn_by": "the owner", "changed_by": "the owner"}
    assert by_id["shape:t-ellipse"]["kind"] == "ellipse" and "text" not in by_id["shape:t-ellipse"]
    assert (by_id["shape:t-text"]["kind"], by_id["shape:t-text"]["text"]) == ("text", "Label")
    assert (by_id["shape:t-frame"]["kind"], by_id["shape:t-frame"]["text"]) == ("frame", "Group")
    assert by_id["shape:t-line"]["kind"] == "line"
    assert (by_id["shape:t-arrow"]["from"], by_id["shape:t-arrow"]["to"]) == ({"note_id": 1}, {"note_id": 2})


def test_a_shape_inside_a_frame_reads_where_it_is_on_the_board() -> None:
    frame = _real("shape:t-frame")
    inside = _real("shape:t-rect") | {"id": "shape:inside", "parentId": frame["id"], "x": 10, "y": 20}

    (summary,) = [summary for summary in whiteboard.summarize([frame, inside]) if summary["id"] == "shape:inside"]

    assert (summary["x"], summary["y"]) == (frame["x"] + 10, frame["y"] + 20)


@pytest.mark.parametrize(
    "item, real_id",
    [
        ({"kind": "rectangle", "x": 1, "y": 2, "w": 30, "h": 40, "text": "Box"}, "shape:t-rect"),
        ({"kind": "ellipse", "x": 1, "y": 2, "w": 30, "h": 40}, "shape:t-ellipse"),
        ({"kind": "text", "x": 1, "y": 2, "text": "Label"}, "shape:t-text"),
        ({"kind": "frame", "x": 1, "y": 2, "w": 300, "h": 400, "text": "Group"}, "shape:t-frame"),
        ({"kind": "arrow", "from": {"note_id": 1}, "to": {"note_id": 2}}, "shape:t-arrow"),
    ],
)
def test_what_an_agent_draws_takes_the_form_tldraw_writes(item: dict[str, Any], real_id: str) -> None:
    records, _ = whiteboard.draw([item], "Ada", NOTES.get, [])
    drawn, real = _shape(records), _real(real_id)

    assert set(drawn) == set(real)
    assert {name: _kind_of(value) for name, value in drawn["props"].items()} == {
        name: _kind_of(value) for name, value in real["props"].items()
    }
    assert (drawn["parentId"], drawn["meta"], drawn["type"]) == ("page:page", {"addedBy": "Ada"}, real["type"])
    # Under the sticky notes, which the board numbers from a1 up.
    assert drawn["index"].startswith("a0") and not drawn["index"].endswith("0")


def test_an_arrow_ties_to_notes_and_to_a_shape_drawn_in_the_same_call() -> None:
    records, ids = whiteboard.draw(
        [
            {"kind": "cloud", "x": 600, "y": 0, "w": 200, "h": 100, "text": "Ideas"},
            {"kind": "arrow", "from": {"note_id": 3}, "to": {"item": 0}, "text": "for later", "color": "red"},
        ],
        "Ada",
        NOTES.get,
        [],
    )

    real_tie = next(record for record in REAL_RECORDS if record["typeName"] == "binding")
    ties = [record for record in records if record["typeName"] == "binding"]
    assert [(tie["fromId"], tie["toId"], tie["props"]["terminal"]) for tie in ties] == [
        (ids[1], "shape:note-3", "start"),
        (ids[1], ids[0], "end"),
    ]
    assert all(set(tie) == set(real_tie) and set(tie["props"]) == set(real_tie["props"]) for tie in ties)
    arrow = next(summary for summary in whiteboard.summarize(records) if summary["id"] == ids[1])
    assert (arrow["from"], arrow["to"], arrow["text"], arrow["color"]) == ({"note_id": 3}, {"shape_id": ids[0]}, "for later", "red")
    # From the note's middle to the cloud's.
    assert (arrow["x"], arrow["y"]) == (100, 548)


@pytest.mark.parametrize(
    "items, message",
    [
        ([], "items must be a list of 1 to 50 things to draw"),
        ([{"kind": "blob"}], "items[0]: kind must be one of"),
        ([{"kind": "rectangle", "x": 0, "y": 0, "w": 0, "h": 10}], "items[0] (rectangle): w must be more than 0"),
        ([{"kind": "text", "x": 0, "y": 0, "text": "  "}], "items[0] (text): text must be text of at most 5000 characters, not empty"),
        ([{"kind": "ellipse", "x": 0, "y": 0, "w": 9, "h": 9, "color": "teal"}], "items[0] (ellipse): color must be one of black"),
        ([{"kind": "arrow", "from": {"note_id": 7}, "to": {"x": 0, "y": 0}}], "items[0] (arrow): from: there is no sticky note 7"),
        ([{"kind": "arrow", "from": {"note_id": 1}, "to": {"note_id": 1}}], "items[0] (arrow): An arrow cannot run from a shape to itself"),
        ([{"kind": "arrow", "from": {"item": 0}, "to": {"note_id": 1}}], "items[0] (arrow): item must name an earlier item"),
        ([{"kind": "arrow", "from": {"shape_id": "shape:nothing"}, "to": {"note_id": 1}}], "there is no shape shape:nothing"),
    ],
)
def test_nothing_is_drawn_from_what_cannot_be(items: list[Any], message: str) -> None:
    with pytest.raises(whiteboard.DrawingError) as raised:
        whiteboard.draw(items, "Ada", NOTES.get, [])

    assert message in str(raised.value)


def test_erasing_a_frame_takes_what_is_inside_it_its_ties_and_a_picture_no_longer_shown() -> None:
    frame = _real("shape:t-frame")
    inside = _real("shape:t-ellipse") | {"id": "shape:inside", "parentId": frame["id"]}
    picture = {"id": "asset:photo", "typeName": "asset", "type": "image", "props": {}}
    photo = {"id": "shape:photo", "typeName": "shape", "type": "image", "parentId": frame["id"], "props": {"assetId": "asset:photo"}}
    tie = next(record for record in REAL_RECORDS if record["typeName"] == "binding") | {"id": "binding:tie", "toId": "shape:inside"}
    drawn = [frame, inside, picture, photo, tie, _real("shape:t-rect")]

    gone = whiteboard.erase([frame["id"]], drawn)

    assert gone == sorted([frame["id"], "shape:inside", "shape:photo", "asset:photo", "binding:tie"])


def test_erasing_refuses_a_sticky_note_and_a_shape_not_there() -> None:
    with pytest.raises(whiteboard.DrawingError, match="is a sticky note: delete it with delete_sticky_note"):
        whiteboard.erase(["shape:note-1"], REAL_RECORDS)
    with pytest.raises(whiteboard.DrawingError, match="There is no drawn shape shape:gone"):
        whiteboard.erase(["shape:gone"], REAL_RECORDS)


def test_rich_text_round_trips_plain_words() -> None:
    assert whiteboard.text_of(whiteboard.rich_text("First line\n\nThird")) == "First line\n\nThird"


# -- frames hold what is drawn inside them --------------------------------------------------------


def test_shapes_and_text_drawn_inside_a_frame_in_the_same_call_are_the_frames() -> None:
    items = [
        {"kind": "frame", "x": 100, "y": 100, "w": 400, "h": 700, "text": "Home screen"},
        {"kind": "rectangle", "x": 140, "y": 160, "w": 300, "h": 60, "text": "Search"},
        {"kind": "text", "x": 140, "y": 260, "text": "quick dinner baking"},
        {"kind": "frame", "x": 120, "y": 400, "w": 200, "h": 200, "text": "Card"},
        {"kind": "ellipse", "x": 140, "y": 420, "w": 40, "h": 40},
        {"kind": "rectangle", "x": 450, "y": 160, "w": 300, "h": 60, "text": "Sticks out"},
        {"kind": "arrow", "from": {"item": 1}, "to": {"item": 5}},
    ]

    records, ids = whiteboard.draw(items, "Ada", NOTES.get, [])
    by_id = {record["id"]: record for record in records}
    home, search, words, card, dot, outside, arrow = (by_id[shape_id] for shape_id in ids)

    assert (search["parentId"], search["x"], search["y"]) == (home["id"], 40, 60)
    assert (words["parentId"], words["x"], words["y"]) == (home["id"], 40, 160)
    assert (card["parentId"], card["x"], card["y"]) == (home["id"], 20, 300)
    assert (dot["parentId"], dot["x"], dot["y"]) == (card["id"], 20, 20)
    assert outside["parentId"] == arrow["parentId"] == home["parentId"] == "page:page"
    summaries = {summary["id"]: summary for summary in whiteboard.summarize(records)}
    assert (summaries[dot["id"]]["x"], summaries[dot["id"]]["y"]) == (140, 420)


# -- pictures from outside ----------------------------------------------------------------------------


def _picture(width: int = 390, height: int = 780, caption: str = "Home") -> whiteboard.BoardPicture:
    return whiteboard.BoardPicture(data_url="data:image/png;base64,iVBORw0KGgo=", width=width, height=height, file_size=400, caption=caption)


def test_pictures_take_the_form_tldraw_writes_a_dropped_picture_in() -> None:
    records, gone, frame_id = whiteboard.picture_frame("Home v2 mock", [_picture()], None, [], [], "etch")
    image = next(record for record in records if record.get("type") == "image" and record["typeName"] == "shape")
    asset = next(record for record in records if record["typeName"] == "asset")
    real_image, real_asset = _real("shape:t-image"), _real("asset:t-image")

    assert gone == []
    assert set(image) == set(real_image) and set(asset) == set(real_asset)
    assert {name: _kind_of(value) for name, value in image["props"].items()} == {
        name: _kind_of(value) for name, value in real_image["props"].items() if value is not None
    } | {"crop": "NoneType"}
    assert {name: _kind_of(value) for name, value in asset["props"].items()} == {name: _kind_of(value) for name, value in real_asset["props"].items()}
    assert (image["parentId"], image["props"]["assetId"]) == (frame_id, asset["id"])
    assert (image["props"]["w"], image["props"]["h"]) == (320, 640)
    assert (asset["props"]["w"], asset["props"]["h"]) == (390, 780)


def test_pictures_go_in_a_row_below_the_frame_named_or_beside_it_and_replace_a_frame_of_the_same_name() -> None:
    near = _real("shape:t-frame")  # at 600, 100, 400 by 300
    pictures = [_picture(caption="Home"), _picture(200, 400, caption="Tap a recipe")]

    records, _, frame_id = whiteboard.picture_frame("Home v2 mock", pictures, near["id"], [near], [], "etch")
    frame = next(record for record in records if record["id"] == frame_id)
    images = [record for record in records if record.get("type") == "image" and record["typeName"] == "shape"]
    captions = [record for record in records if record.get("type") == "text"]
    assert (frame["x"], frame["y"], frame["props"]["name"]) == (600, 100 + 300 + whiteboard.PICTURE_FRAME_DISTANCE, "Home v2 mock")
    assert [(image["x"], image["y"]) for image in images] == [(40, 40), (40 + 320 + 40, 40)]
    assert [whiteboard.text_of(caption["props"]["richText"]) for caption in captions] == ["Home", "Tap a recipe"]
    assert frame["props"]["w"] == 40 + 320 + 40 + 200 + 40

    below_taken = _real("shape:t-rect") | {"id": "shape:below", "x": 600, "y": 500, "props": {**_real("shape:t-rect")["props"], "w": 300, "h": 100}}
    records, _, frame_id = whiteboard.picture_frame("Other", pictures, near["id"], [near, below_taken], [], "etch")
    frame = next(record for record in records if record["id"] == frame_id)
    assert (frame["x"], frame["y"]) == (600 + 400 + whiteboard.PICTURE_FRAME_DISTANCE, 100)

    first, _, first_id = whiteboard.picture_frame("Home v2 mock", pictures, near["id"], [near], [], "etch")
    moved_first = [record | ({"x": 0, "y": 2000} if record["id"] == first_id else {}) for record in first]
    again, gone, _ = whiteboard.picture_frame("Home v2 mock", [_picture()], near["id"], [near, *moved_first], [], "etch")
    assert set(gone) == {record["id"] for record in first}
    frame = next(record for record in again if record.get("type") == "frame")
    assert (frame["x"], frame["y"]) == (0, 2000)


# -- changing in place, and named groups -------------------------------------------------------------


def _geo(shape_id: str, x: float, parent: str = "page:page", index: str = "a1", geo: str = "ellipse") -> dict[str, Any]:
    return _real("shape:t-ellipse") | {"id": shape_id, "x": x, "y": 0, "parentId": parent, "index": index, "meta": {},
                                       "props": _real("shape:t-ellipse")["props"] | {"geo": geo, "w": 50, "h": 50}}


def test_a_shape_drawn_inside_a_frame_already_on_the_board_goes_into_it() -> None:
    frame: dict[str, Any] = _real("shape:t-frame") | {"id": "shape:screen", "x": 1000, "y": 500, "parentId": "page:page"}
    frame["props"] = {**frame["props"], "w": 400, "h": 800}

    records, ids = whiteboard.draw([{"kind": "rectangle", "x": 1040, "y": 560, "w": 100, "h": 40}], "Ada", NOTES.get, [frame])

    assert (records[0]["parentId"], records[0]["x"], records[0]["y"]) == ("shape:screen", 40, 60)


def test_changing_keeps_ids_and_a_group_passes_its_style_on() -> None:
    group = {"id": "shape:g", "typeName": "shape", "type": "group", "x": 100, "y": 100, "parentId": "page:page", "index": "a1",
             "props": {}, "meta": {"mlemGroup": {"name": "stories", "note": "", "made": True}}}
    words = _real("shape:t-text") | {"id": "shape:words", "parentId": "shape:g", "index": "a3"}
    drawn = [group, _geo("shape:a", 0, "shape:g", "a1"), _geo("shape:b", 60, "shape:g", "a2"), words]

    changed = {record["id"]: record for record in whiteboard.change([{"shape_id": "shape:g", "kind": "triangle", "color": "red", "x": 0, "y": 0}], drawn)}

    assert (changed["shape:g"]["x"], changed["shape:g"]["y"], changed["shape:g"]["meta"]) == (0, 0, group["meta"])
    assert {changed[i]["props"]["geo"] for i in ("shape:a", "shape:b")} == {"triangle"}
    assert {changed[i]["parentId"] for i in ("shape:a", "shape:b")} == {"shape:g"}
    assert changed["shape:words"]["props"]["color"] == "red" and "geo" not in changed["shape:words"]["props"]
    one = whiteboard.change([{"shape_id": "shape:words", "text": "A much longer line", "size": "l"}], drawn)[0]
    assert whiteboard.text_of(one["props"]["richText"]) == "A much longer line" and one["props"]["w"] == 18 * 20


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"shape_id": "shape:a", "kind": "blob"}, "kind must be one of"),
        ({"shape_id": "shape:a", "x": 5}, "give x and y together"),
        ({"shape_id": "shape:a"}, "say what to change"),
        ({"shape_id": "shape:a", "rotation": 1}, "rotation cannot be changed"),
        ({"shape_id": "shape:words", "kind": "star"}, "only a shape's outline changes kind"),
        ({"shape_id": "shape:words", "text": ""}, "a text cannot be empty"),
        ({"shape_id": "shape:gone", "color": "red"}, "there is no drawn shape shape:gone"),
    ],
)
def test_changes_that_cannot_be_are_refused(item: dict[str, Any], message: str) -> None:
    drawn = [_geo("shape:a", 0), _real("shape:t-text") | {"id": "shape:words"}]

    with pytest.raises(whiteboard.DrawingError, match=message):
        whiteboard.change([item], drawn)


def test_naming_shapes_makes_a_group_as_the_board_does_and_one_shape_carries_its_own_name() -> None:
    frame = _real("shape:t-frame") | {"id": "shape:screen", "x": 1000, "y": 0, "parentId": "page:page"}
    drawn = [frame, _geo("shape:a", 40, "shape:screen", "a2"), _geo("shape:b", 100, "shape:screen", "a5")]

    records, holder = whiteboard.name_group(["shape:a", "shape:b"], "Icons", "Top row", None, "Ada", drawn)
    group, a, b = records

    assert (group["id"], group["type"], group["parentId"], group["index"], group["x"]) == (holder, "group", "shape:screen", "a5", 40)
    assert group["meta"]["mlemGroup"] == {"name": "Icons", "note": "Top row", "made": True, "addedBy": "Ada"}
    assert [(a["parentId"], a["x"]), (b["parentId"], b["x"])] == [(holder, 0), (holder, 60)]
    alone, _ = whiteboard.name_group(["shape:a"], "Logo", None, None, "Ada", drawn)
    assert (alone[0]["type"], alone[0]["meta"]["mlemGroup"]["made"]) == ("geo", False)
    with pytest.raises(whiteboard.DrawingError, match="is inside shape:screen, which is in the group already"):
        whiteboard.name_group(["shape:screen", "shape:a"], "Both", None, None, "Ada", drawn)


def test_a_shape_joining_a_shape_named_on_its_own_makes_a_group_that_takes_the_name() -> None:
    named = _geo("shape:logo", 0) | {"meta": {"mlemGroup": {"name": "Logo", "note": "Keep it", "made": False}}}
    drawn = [named, _geo("shape:b", 60)]

    records, holder = whiteboard.name_group(["shape:b"], "logo", None, "Brand", "Ada", drawn)

    by_id = {record["id"]: record for record in records}
    assert by_id[holder]["type"] == "group"
    assert by_id[holder]["meta"]["mlemGroup"] == {"name": "Brand", "note": "Keep it", "made": True}
    assert "mlemGroup" not in by_id["shape:logo"]["meta"]
    assert by_id["shape:logo"]["parentId"] == by_id["shape:b"]["parentId"] == holder


def test_a_concept_name_stands_for_a_group_in_one_piece_so_each_screen_has_its_own() -> None:
    screens = []
    for screen_id, x in (("shape:one", 0), ("shape:two", 1000)):
        screen: dict[str, Any] = _real("shape:t-frame") | {"id": screen_id, "x": x, "y": 0, "parentId": "page:page"}
        screen["props"] = {**screen["props"], "w": 360, "h": 720}
        screens.append(screen)
    header = {"id": "shape:header", "typeName": "shape", "type": "group", "x": 20, "y": 20, "parentId": "shape:one",
              "index": "a3", "props": {}, "meta": {"mlemGroup": {"name": "Header", "note": "Top", "made": True}}}
    drawn = [*screens, header, _geo("shape:a", 0, "shape:header", "a1"), _geo("shape:b", 60, "shape:header", "a2")]

    # Drawn on the second screen: a Header of its own there, the first screen's left as it was.
    put, ids = whiteboard.draw([{"kind": "rectangle", "x": 1020, "y": 20, "w": 320, "h": 40},
                                {"kind": "ellipse", "x": 1300, "y": 20, "w": 40, "h": 40}], "Ada", NOTES.get, drawn)
    records, _, placed = whiteboard.place(put, ids, None, "Header", None, "Ada", drawn)

    by_id = {record["id"]: record for record in records}
    made = by_id[placed["group"]["id"]]
    assert (made["type"], made["parentId"], made["meta"]["mlemGroup"]["name"]) == ("group", "shape:two", "Header")
    assert {by_id[i]["parentId"] for i in ids} == {made["id"]} and "shape:header" not in by_id
    # Drawn on the first screen: into its Header.
    put, ids = whiteboard.draw([{"kind": "rectangle", "x": 20, "y": 80, "w": 50, "h": 20}], "Ada", NOTES.get, drawn)
    records, _, placed = whiteboard.place(put, ids, None, "header", None, "Ada", drawn)
    assert placed["group"]["id"] == "shape:header"
    assert next(record for record in records if record["id"] == ids[0])["parentId"] == "shape:header"
    # Named by hand on the second screen too, and renamed only against names on its own screen.
    loose = _geo("shape:c", 40, "shape:two", "a4")
    named, holder = whiteboard.name_group(["shape:c"], "Header", None, None, "Ada", [*drawn, loose])
    assert (holder, named[0]["parentId"]) == ("shape:c", "shape:two")
    renamed, _ = whiteboard.name_group(["shape:c"], "Search", None, "Header", "Ada", [*drawn, loose])
    assert renamed[0]["meta"]["mlemGroup"]["name"] == "Header"


def test_replacing_every_shape_of_a_group_with_one_hands_it_the_name() -> None:
    group = {"id": "shape:g", "typeName": "shape", "type": "group", "x": 0, "y": 0, "parentId": "page:page", "index": "a1",
             "props": {}, "meta": {"mlemGroup": {"name": "stories", "note": "Round", "made": True}}}
    drawn = [group, _geo("shape:a", 0, "shape:g", "a1"), _geo("shape:b", 60, "shape:g", "a2")]
    put, ids = whiteboard.draw([{"kind": "rectangle", "x": 0, "y": 0, "w": 110, "h": 50}], "Ada", NOTES.get, drawn)

    records, gone, placed = whiteboard.place(put, ids, ["shape:a", "shape:b"], None, None, "Ada", drawn)

    assert sorted(gone) == ["shape:a", "shape:b", "shape:g"]
    new = next(record for record in records if record["id"] == ids[0])
    assert (new["parentId"], new["meta"]["mlemGroup"]) == ("page:page", {"name": "stories", "note": "Round", "made": False})
    assert placed == {"group": {"name": "stories", "id": ids[0]}}
