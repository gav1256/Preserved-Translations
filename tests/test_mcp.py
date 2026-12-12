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
            assert {"list_books", "import_book", "read_pages", "get_next_page",
                    "save_page", "render_book"} <= names

            async def call(name, **args):
                res = await s.call_tool(name, args)
                assert not getattr(res, "is_error", getattr(res, "isError", False)), res
                return res.content[0].text

            book = json.loads(await call("import_book", path=str(package)))
            await call("read_pages", book_id=book["id"])
            while True:
                text = await call("get_next_page", book_id=book["id"])
                if text.startswith("All pages"):
                    break
                page = text.split("Page ", 1)[1].split(" ", 1)[0]
                assert "SYSTEM:" in text
                req = json.loads(text.split("USER:\n", 1)[1])
                assert req["paragraphs"]
                answer = {"translations": {pp["id"]: "שלום עולם" for pp in req["paragraphs"]
                                           if not pp.get("keep")}, "terms": []}
                msg = await call("save_page", book_id=book["id"], page=page,
                                 answer=json.dumps(answer, ensure_ascii=False))
                assert msg.startswith("Saved"), msg
            out = await call("render_book", book_id=book["id"])
            assert out.startswith("Wrote ") and out.endswith(".pdf")
            st = json.loads(await call("list_books"))[0]
            assert (st["translated"], st["rendered"]) == (2, 2)

    asyncio.run(go())
