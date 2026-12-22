"""server.json is our public entry in the MCP Registry, so it must say what the server says."""

import json
from pathlib import Path

from app.mcp.server import SERVER_INFO

ENTRY = Path(__file__).resolve().parents[2] / "server.json"


def test_registry_entry_matches_the_server():
    entry = json.loads(ENTRY.read_text())
    assert entry["version"] == SERVER_INFO["version"]
    assert entry["title"] == SERVER_INFO["title"]
    assert entry["remotes"] == [{"type": "streamable-http", "url": "https://tenantaccess.me/mcp"}]
    assert len(entry["description"]) <= 100
