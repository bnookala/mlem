"""Agent keys over a stand-in for the workspace's agent-access program: where the list is published, and what an
unreadable answer does."""

import pytest

from todo import agent_keys
from todo.testing import FakeAgentAccess


def test_the_public_address_is_this_apps_label_under_the_shared_domain(agent_access: FakeAgentAccess) -> None:
    agent_access.share("ws-9.imbue.dev", "q7")

    assert agent_keys.public_origin() == "https://q7.ws-9.imbue.dev"


def test_an_unshared_workspace_still_knows_its_address_once_it_was_shared(agent_access: FakeAgentAccess) -> None:
    agent_access.share("ws-9.imbue.dev", "q7", is_published=False)
    agent_access.answer("list", {"agents": []})

    access = agent_keys.describe_access()

    assert (access.is_published, access.mcp_url) == (False, "https://q7.ws-9.imbue.dev/mcp")


def test_there_is_no_public_address_without_a_domain_a_registry_or_a_label(agent_access: FakeAgentAccess) -> None:
    assert agent_keys.public_origin() is None

    agent_access.share("ws-9.imbue.dev", "q7")
    agent_access.share_domain_file.write_text("  \n")
    assert agent_keys.public_origin() is None

    agent_access.share("ws-9.imbue.dev", "q7")
    agent_access.apps_registry.write_text('[[apps]]\nname = "todo"\n')
    assert agent_keys.public_origin() is None

    agent_access.apps_registry.write_text("[[apps]\nname = ")
    assert agent_keys.public_origin() is None


@pytest.mark.parametrize("stdout", ["Revoked agent-1 (Copilot)", "[1, 2]"])
def test_an_answer_that_is_not_a_json_object_is_an_agent_access_error(agent_access: FakeAgentAccess, stdout: str) -> None:
    agent_access.answer_text("list", stdout)

    with pytest.raises(agent_keys.AgentAccessError, match="answered something unreadable"):
        agent_keys.describe_access()


def test_a_failure_with_nothing_on_stderr_says_how_it_exited(agent_access: FakeAgentAccess) -> None:
    agent_access.fail_without_json("list", "", code=3)

    with pytest.raises(agent_keys.AgentAccessError, match="agent-access exited 3"):
        agent_keys.describe_access()
