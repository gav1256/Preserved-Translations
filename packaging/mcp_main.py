"""PyInstaller entry for pt-mcp.exe: the MCP server with a console, so a chat
app on Windows can talk to it over stdin/stdout."""
import sys

from preserved_translations.desktop.__main__ import selftest
from preserved_translations.mcp_server import main

if "selftest" in sys.argv:
    sys.exit(selftest())
port = int(sys.argv[sys.argv.index("--http") + 1]) if "--http" in sys.argv else None
main(http_port=port)
