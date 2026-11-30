"""Reading the add box: an ask for an agent, or for a board of its own, comes off the task's title."""

import pytest

from todo.typed import TypedTask, read_typed_task


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Call mum", TypedTask(title="Call mum")),
        ("Have an agent compare flights to Lisbon", TypedTask(title="Compare flights to Lisbon", for_agents=True)),
        ("get the AI to find a plumber", TypedTask(title="Find a plumber", for_agents=True)),
        ("Plan the garden, add a whiteboard and stickies", TypedTask(title="Plan the garden", board="both")),
        ("add a task to plan the garden, add a whiteboard", TypedTask(title="Plan the garden", board="whiteboard")),
        ("Redo the kitchen. Add stickies", TypedTask(title="Redo the kitchen", board="stickies")),
        ("have an agent research lodges, add whiteboard and stickies", TypedTask(title="Research lodges", for_agents=True, board="both")),
        # Not asks: shopping for sticky notes, and a lock for the shed.
        ("Buy pens and sticky notes", TypedTask(title="Buy pens and sticky notes")),
        ("add a lock to the shed door", TypedTask(title="add a lock to the shed door")),
    ],
)
def test_the_add_box_reads_asks_for_an_agent_and_a_board(text: str, expected: TypedTask) -> None:
    assert read_typed_task(text) == expected
