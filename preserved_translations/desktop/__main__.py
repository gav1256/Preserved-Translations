"""Entry point of the packaged app. `PreservedTranslations mcp` runs the MCP
server (what Claude/ChatGPT desktop launch); anything else opens the window."""
import sys


def selftest() -> int:
    """Checks the packaged app can lay out Hebrew (FriBiDi, fonts). Exit code 0 = fine."""
    from ..jobs import check_setup
    problems = [p for p in check_setup() if "Tesseract" not in p]
    print("\n".join(problems) or "ok")
    return 1 if problems else 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        sys.exit(selftest())
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        from ..mcp_server import main as mcp_main
        port = None
        if "--http" in sys.argv:
            port = int(sys.argv[sys.argv.index("--http") + 1])
        mcp_main(http_port=port)
        return
    from .app import run
    run()


if __name__ == "__main__":
    main()
