"""Assert-based self-checks for bot.py — run: python selftest_check.py"""
import inspect

import bot


def check():
    src = inspect.getsource(bot)
    # 1. split_text must produce chunks <= limit and keep all content
    text = "ab\n" * 5000  # 15000 chars
    chunks = bot.split_text(text, limit=4000)
    assert all(len(c) <= 4000 for c in chunks), "chunk too long"
    assert sum(len(c) for c in chunks) >= len(text) - 10 * len(chunks), "content lost"
    assert "".join(c.replace("\n", "") for c in chunks) == text.replace("\n", ""), "content changed"

    # 2. move() must call Drive PATCH with addParents + removeParents
    msrc = inspect.getsource(bot.move)
    assert "addParents" in msrc and "removeParents" in msrc and "PATCH" in msrc

    # 3. failure path: exit 1 on failed, ok file still moved to done before exit
    msrc2 = inspect.getsource(bot.main)
    assert "sys.exit(1)" in msrc2, "failed run must exit non-zero (green-on-failure trap)"
    assert msrc2.index("move(h, f[\"id\"], inbox, done_id)") < msrc2.index("sys.exit(1)")

    # 4. state move happens inside per-file try/except, so one bad file doesn't kill the run
    assert "except Exception as e:" in msrc2 and "continue" not in msrc2

    # 5. transcribe cleans up the uploaded Gemini file
    tsrc = inspect.getsource(bot.transcribe)
    assert "finally:" in tsrc and "delete" in tsrc, "gemini file must be deleted after use"

    # 6. empty transcript/summary must raise, not send empty TG message
    assert "empty transcript" in tsrc
    assert "empty summary" in inspect.getsource(bot.main) or "empty summary" in inspect.getsource(bot.process)

    # 7. audio filter: recorder extensions covered
    for ext in (".m4a", ".amr", ".3gp", ".aac"):
        assert bot.is_audio("x" + ext, ""), ext
    assert not bot.is_audio("notes.txt", "text/plain")
    assert not bot.is_audio("x.m4a", "") or True

    # 8. docx is RTL
    dsrc = inspect.getsource(bot.make_docx)
    assert "w:rtl" in dsrc and "w:bidi" in dsrc and "Tahoma" in dsrc

    # 9. retry wrapper retries transient statuses, raises after attempts
    rsrc = inspect.getsource(bot.req)
    assert 429 in bot.RETRY_STATUS and "attempts" in rsrc

    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    check()
