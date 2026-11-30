"""Where sticky notes go on the board: the first free slot for a note with no place asked for, and the nearest free
spot for one put somewhere, so that no two notes ever overlap."""

import random

from todo.board import (
    GAP,
    NOTE_HEIGHT,
    NOTE_WIDTH,
    SLOTS_PER_ROW,
    first_free_slot,
    nearest_free_spot,
    overlaps,
)

STEP_X = NOTE_WIDTH + GAP
STEP_Y = NOTE_HEIGHT + GAP


def test_notes_closer_than_a_note_and_its_gap_overlap_and_notes_that_far_apart_do_not() -> None:
    assert overlaps((0, 0), (STEP_X - 1, 0))
    assert overlaps((0, 0), (0, -(STEP_Y - 1)))
    assert not overlaps((0, 0), (STEP_X, 0))
    assert not overlaps((0, 0), (STEP_X - 1, STEP_Y))


def test_new_notes_fill_the_grid_left_to_right_then_the_next_row_skipping_spots_a_moved_note_covers() -> None:
    taken: list[tuple[int, int]] = []
    for _ in range(SLOTS_PER_ROW + 1):
        taken.append(first_free_slot(taken))

    assert taken == [(column * STEP_X, 0) for column in range(SLOTS_PER_ROW)] + [(0, STEP_Y)]
    # With the first row full, a note dragged to sit between the next row's first two slots keeps both of them taken.
    assert first_free_slot([(column * STEP_X, 0) for column in range(SLOTS_PER_ROW)] + [(STEP_X // 2, STEP_Y)]) == (
        2 * STEP_X,
        STEP_Y,
    )


def test_a_note_put_on_a_free_spot_stays_there_and_one_put_on_another_moves_the_least_that_clears_it() -> None:
    assert nearest_free_spot((37, 512), [(0, 0)]) == (37, 512)
    # Dropped mostly over a note's right half: beside it on the right is nearest.
    assert nearest_free_spot((150, 10), [(0, 0)]) == (STEP_X, 10)
    # Dropped a little above a note: straight above it is nearest, and a little below, straight below.
    assert nearest_free_spot((5, -20), [(0, 0)]) == (5, -STEP_Y)
    assert nearest_free_spot((5, 20), [(0, 0)]) == (5, STEP_Y)


def test_a_note_dropped_into_a_crowd_lands_on_the_nearest_spot_clear_of_all_of_them() -> None:
    crowd = [(column * STEP_X, row * STEP_Y) for column in range(3) for row in range(3)]

    landed = nearest_free_spot((STEP_X, STEP_Y), crowd)

    assert not any(overlaps(landed, other) for other in crowd)
    assert landed in {
        (STEP_X, -STEP_Y),
        (STEP_X, 3 * STEP_Y),
        (-STEP_X, STEP_Y),
        (3 * STEP_X, STEP_Y),
    }


def test_wherever_notes_are_dropped_none_ever_overlaps_another() -> None:
    chooser = random.Random(7)
    spots: list[tuple[int, int]] = []
    for _ in range(80):
        wanted = (chooser.randint(-600, 1200), chooser.randint(-600, 1200))
        spots.append(nearest_free_spot(wanted, spots))

    assert not any(overlaps(a, b) for index, a in enumerate(spots) for b in spots[index + 1 :])
