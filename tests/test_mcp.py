"""The MCP server as Claude/ChatGPT desktop would use it, over stdio."""
import asyncio
import json
import sys

import pytest

from .conftest import needs_tesseract

mcp = pytest.importorskip("mcp")


@needs_tesseract
def test_mcp_round_trip(tmp_path, package):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=[
            "-m", "preserved_translations", "mcp", "--library", str(tmp_path / "lib")])
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            assert {"list_books", "import_book", "read_pages", "get_pages_to_translate",
                    "save_translation", "render_book"} <= names

            async def call(name, **args):
                res = await s.call_tool(name, args)
                assert not getattr(res, "is_error", getattr(res, "isError", False)), res
                return res.content[0].text

            book = json.loads(await call("import_book", path=str(package)))
            await call("read_pages", book_id=book["id"])
            while True:
                text = await call("get_pages_to_translate", book_id=book["id"], count=5)
                if text.startswith("All pages"):
                    break
                data = json.loads(text)
                assert "Hebrew" in data["instructions"] and "image" not in json.dumps(data["pages"])
                for pg in data["pages"]:
                    tr = {sg["id"]: "שלום עולם" for sg in pg["segments"] if sg["kind"] == "text"}
                    await call("save_translation", book_id=book["id"], page=pg["page"], translation=tr)
            out = await call("render_book", book_id=book["id"])
            assert out.startswith("Wrote ") and out.endswith(".pdf")
            st = json.loads(await call("list_books"))[0]
            assert (st["translated"], st["rendered"]) == (2, 2)

    asyncio.run(go())
