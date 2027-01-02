"""GET /setup: how an agent connects itself to this home, in words for the agent. Anybody may read it: it holds the
home's address and nothing else of it."""

from limn.web.reply import Reply

PATH = "/setup"
_KIND = "text/markdown; charset=utf-8"

# Each way is the one the program's own documentation gives for a server over HTTP that lets people in by OAuth.
_TEXT = """\
# Connect this agent to Limn

Limn shows a paper's PDF. People mark places in it with a note, and you read and answer those pins with the tools of its
MCP server. Your user asked you to set it up. The server is:

    {address}/mcp

Do the steps of the program you run in, and no other. Each ends with a page in the user's browser where they press
[허용] (Allow). Nobody types a password or a token: the page already knows who they are.

## Claude Code

    claude mcp add --scope user --transport http limn {address}/mcp
    claude mcp login limn

The second command waits for the browser. Ask the user to run it in a terminal of their own, or to type `/mcp` here and
choose `limn`. When the browser is on another computer than the terminal, `claude mcp login limn --no-browser` prints the
address to open, and takes the address the browser ends at.

## Codex

    codex mcp add limn --url {address}/mcp
    codex mcp login limn

When the browser is on another computer than the terminal, `codex mcp login limn --no-browser` does the same.

Codex keeps the sign-in in the keyring of the system. On a Linux without a desktop it may wait there for ever after the
page says it is complete. Then stop it, put `mcp_oauth_credentials_store = "file"` at the top of `~/.codex/config.toml`
and run the login again.

## Cursor

Add this to `~/.cursor/mcp.json`, next to the servers that are there, and ask the user to press Connect in the MCP
settings:

    {{"mcpServers": {{"limn": {{"url": "{address}/mcp"}}}}}}

## Antigravity

Add this to `~/.gemini/config/mcp_config.json`, next to the servers that are there, and ask the user to sign in from the
MCP settings:

    {{"mcpServers": {{"limn": {{"serverUrl": "{address}/mcp"}}}}}}

## Any other program

Add a remote MCP server (Streamable HTTP) with the URL above, in the way its documentation says. If it takes none, ask the
user for a command from [에이전트 연결] (Connect agent) on {address}/ under "다른 방법" (Other ways): it is run once on
this computer and connects it without MCP.

## Then

Start a new session if the tools do not show. In the folder of the paper, call `read_guide` and then `list_pins` with
`repository` set to the output of `git remote get-url origin`. Tell the user how many pins are open, and that from now on
they only say "check the pins" (핀 확인해줘).
"""


def setup_answer(address: str) -> Reply:
    """The text, for the home at this address."""
    return Reply(200, _TEXT.format(address=address).encode(), _KIND)
