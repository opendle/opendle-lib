"""Tests for app links that open in one workspace."""

import pytest

from opendle.workspace_links import workspace_link


@pytest.mark.parametrize(
    ("path", "link"),
    [
        ("/posts", "/posts?workspace=w1"),
        ("/posts/review?open=p1", "/posts/review?open=p1&workspace=w1"),
        ("/projects/x/edit#shot-3", "/projects/x/edit?workspace=w1#shot-3"),
        (
            "/settings/channels?channel=c1&error=a%20b#channel-problem",
            "/settings/channels?channel=c1&error=a%20b&workspace=w1#channel-problem",
        ),
        ("/posts?", "/posts?workspace=w1"),
        ("https://app.test/a?b=1", "https://app.test/a?b=1&workspace=w1"),
    ],
)
def test_the_workspace_goes_before_the_fragment(path: str, link: str) -> None:
    """Keep the other parameters and put the workspace before the fragment."""
    assert workspace_link(path, "w1") == link


def test_an_existing_workspace_parameter_stays() -> None:
    """Do not change a link that names its workspace already."""
    assert workspace_link("/a?workspace=w2#x", "w1") == "/a?workspace=w2#x"


def test_the_workspace_id_is_encoded_and_required() -> None:
    """Encode the workspace ID and refuse an empty one."""
    assert workspace_link("/a", "w 1/2") == "/a?workspace=w%201%2F2"
    with pytest.raises(ValueError, match="workspace ID"):
        workspace_link("/a", "")
