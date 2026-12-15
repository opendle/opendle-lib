"""Build app links that open in one workspace.

A user with several workspaces has one current workspace. A link that an
application sends (an alert, a push message, an email, a link of another
service) can open while another workspace is current. The `workspace` query
parameter names the workspace of the target; the web app selects it before
it shows the page (`WorkspaceLinkGate` in `@opendle/ui`).
"""

from urllib.parse import quote, unquote_plus

__all__ = ["WORKSPACE_PARAMETER", "workspace_link"]

WORKSPACE_PARAMETER = "workspace"


def workspace_link(path: str, workspace_id: str) -> str:
    """Return an app path or URL with `workspace=<workspace_id>` in its query.

    The parameter goes after the other query parameters and before the
    `#fragment`, for example `/projects/x/edit?workspace=w1#shot-3`. The
    other parameters and the fragment stay as they are. A link that has a
    `workspace` parameter already is returned without a change.

    Raises:
        ValueError: If the workspace ID is empty.

    """
    if not workspace_id:
        msg = "A workspace link needs a workspace ID."
        raise ValueError(msg)
    base, hash_mark, fragment = path.partition("#")
    _, question_mark, query = base.partition("?")
    names = {unquote_plus(part.partition("=")[0]) for part in query.split("&")}
    if WORKSPACE_PARAMETER in names:
        return path
    separator = "&" if query and not query.endswith("&") else ""
    if not question_mark:
        separator = "?"
    parameter = f"{WORKSPACE_PARAMETER}={quote(workspace_id, safe='')}"
    return f"{base}{separator}{parameter}{hash_mark}{fragment}"
