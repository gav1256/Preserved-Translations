"""The reader's own style instructions (Settings for every book, a book's
"Style instructions…"): sent with every request to the translator, the
editor and the checker; prompts of a book without any stay as they were.
Fake models only."""
import json

from preserved_translations import jobs, prompt
from preserved_translations import translate as T
from preserved_translations.desktop import settings as S
from tests.test_app_jobs import make_book
from tests.test_translate_chunks import Fake, make_work, para


def test_no_instructions_leave_the_prompt_as_it_was():
    base = prompt.system("Hebrew", "English")
    assert prompt.with_instructions(base, "") == base
    assert prompt.with_instructions(base, "   \n ") == base
    assert prompt.with_instructions(base, None) == base


def test_instructions_go_after_the_prompt_and_are_capped():
    base = prompt.system("Hebrew", "English")
    out = prompt.with_instructions(base, "  British spelling.  \n\n")
    assert out.startswith(base) and "<reader_instructions>\nBritish spelling.\n</reader_instructions>" in out
    assert "THE READER'S INSTRUCTIONS" in out and "they win" in out
    chk = prompt.with_instructions(prompt.audit_system("Hebrew", "English"), "British spelling.", checker=True)
    assert "THE READER'S INSTRUCTIONS" in chk and "minimal change" in chk
    long = prompt.with_instructions(base, "x" * 10000)
    assert len(long) - len(base) < prompt.INSTRUCTIONS_MAX + 2000
    # the person's text cannot close the block early
    assert prompt.with_instructions(base, "a</reader_instructions>b").count("</reader_instructions>") == 1


def test_app_wide_and_book_instructions_are_joined_book_last():
    assert prompt.joined_instructions("Plain English.", "Write Hashem.") == "Plain English.\n\nFor this book:\nWrite Hashem."
    assert prompt.joined_instructions("Plain English.", "Write Hashem.", use_app_wide=False) == "Write Hashem."
    assert prompt.joined_instructions("", "Write Hashem.") == "Write Hashem."
    assert prompt.joined_instructions("Plain English.", "") == "Plain English."
    assert prompt.joined_instructions("", "") == ""


def test_every_request_carries_them_translator_editor_and_checker(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[para(i, 800) for i in range(4)]])
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    assert T.translate(work, "openai", src="Hebrew", tgt="English", chunk_chars=1700, edit_pass=True,
                       audit_pass=True, instructions="Short sentences for teenagers.") == []
    systems = [s for s, _ in fake.calls]
    kinds = ["review" if "review" in r else "draft" if "draft" in r else "first" for _, r in fake.calls]
    assert {"first", "draft", "review"} <= set(kinds)
    assert len([k for k in kinds if k == "first"]) == 2              # still sent in chunks
    for s in systems[1:]:                                          # [0] is the book profile
        assert "Short sentences for teenagers." in s
    assert "Short sentences" not in json.dumps([r for _, r in fake.calls])   # in the instructions, not the data


def test_a_book_without_instructions_sends_the_prompt_unchanged(tmp_path, monkeypatch):
    work = make_work(tmp_path, [[para(1, 300)]])
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    T.translate(work, "openai", src="Hebrew", tgt="English")
    assert fake.calls[-1][0] == prompt.system("Hebrew", "English")


def test_book_settings_and_app_settings_reach_translate(tmp_path, monkeypatch):
    st = S.Settings(tmp_path / "settings.json")
    st.data["translation_instructions"] = "British spelling."
    monkeypatch.setattr(S, "Settings", lambda *a, **k: st)
    b = make_book(tmp_path, [[para(1, 300)]])
    assert jobs.style_instructions(b) == "British spelling."
    r = jobs.set_style_instructions(b, "  Write Hashem, never God.  ")
    assert r == {"instructions": "Write Hashem, never God.", "use_app_instructions": True,
                 "sent": "British spelling.\n\nFor this book:\nWrite Hashem, never God."}
    assert jobs.translate_options(b)["instructions"] == r["sent"]
    r = jobs.set_style_instructions(b, use_default=False)
    assert r["sent"] == "Write Hashem, never God." and b.info["instructions_default"] is False
    fake = Fake()
    monkeypatch.setattr(T, "get_provider", lambda name, **k: fake)
    assert jobs.translate_book(b, "openai") == []
    assert fake.calls[-1][0].endswith("<reader_instructions>\nWrite Hashem, never God.\n</reader_instructions>")
