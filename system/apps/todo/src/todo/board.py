"""Where sticky notes go on the board: every note is the same size, and no two ever overlap.

A spot is where a note's top-left corner is. Two notes overlap when they are closer than a note's size plus ``GAP``
along both axes, so every note keeps at least ``GAP`` of board around it. A note added with no place asked for goes
in the first free slot of a grid read left to right, top to bottom; a note put somewhere (dropped by the owner, or
added where they double-clicked) lands on the nearest spot to there that overlaps no note.
"""

from itertools import count, product
from typing import Final

NOTE_WIDTH: Final[int] = 200
NOTE_HEIGHT: Final[int] = 200
GAP: Final[int] = 24
# How many slots a row of the grid holds, for notes added with no place asked for.
SLOTS_PER_ROW: Final[int] = 4

Spot = tuple[int, int]

_STEP_X: Final[int] = NOTE_WIDTH + GAP
_STEP_Y: Final[int] = NOTE_HEIGHT + GAP


def overlaps(a: Spot, b: Spot) -> bool:
    return abs(a[0] - b[0]) < _STEP_X and abs(a[1] - b[1]) < _STEP_Y


def is_free(spot: Spot, others: list[Spot]) -> bool:
    return not any(overlaps(spot, other) for other in others)


def first_free_slot(others: list[Spot]) -> Spot:
    """The first slot of the grid, reading left to right and top to bottom, that overlaps none of ``others``."""
    for index in count():
        row, column = divmod(index, SLOTS_PER_ROW)
        slot = (column * _STEP_X, row * _STEP_Y)
        if is_free(slot, others):
            return slot
    raise AssertionError("unreachable: the grid has a free slot past the last note")


def nearest_free_spot(wanted: Spot, others: list[Spot]) -> Spot:
    """The spot nearest ``wanted`` that overlaps none of ``others``: ``wanted`` itself when it is free.

    The nearest free spot lies on the edge of the area the others keep clear, so it is one of: ``wanted`` moved
    across to just beside a note, moved up or down to just above or below one, or both. Trying those nearest first
    finds it. Moving right past the rightmost note is always free, so one is always found.
    """
    if is_free(wanted, others):
        return wanted
    xs = {wanted[0]} | {other[0] + step for other in others for step in (-_STEP_X, _STEP_X)}
    ys = {wanted[1]} | {other[1] + step for other in others for step in (-_STEP_Y, _STEP_Y)}

    def distance(spot: Spot) -> tuple[int, int, int]:
        return (
            (spot[0] - wanted[0]) ** 2 + (spot[1] - wanted[1]) ** 2,
            spot[1],
            spot[0],
        )

    for spot in sorted(product(xs, ys), key=distance):
        if is_free(spot, others):
            return spot
    raise AssertionError("unreachable: the spot right of the rightmost note is free")


def note_shape_id(note_id: int) -> str:
    """The id the tldraw board gives the shape it draws a note as (what an arrow tied to the note names)."""
    return f"shape:note-{note_id}"
