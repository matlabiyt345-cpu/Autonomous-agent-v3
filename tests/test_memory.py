from agent import memory


def read(path):
    return path.read_text(encoding="utf-8")


# 1. A missing file yields no lessons.
def test_missing_file_has_no_lessons(tmp_path):
    assert memory.load_lessons(tmp_path / "memory.md") == []


# 2. Adding a lesson creates the file with the preamble.
def test_add_lesson_creates_file(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "Use Edit for small changes")
    text = read(path)
    assert text.startswith("# Agent Memory")
    assert "- Use Edit for small changes" in text


# 3. Lessons round-trip through load_lessons.
def test_lessons_round_trip(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "first")
    memory.add_lesson(path, "second")
    assert memory.load_lessons(path) == ["first", "second"]


# 4. Duplicate lessons are not stored twice.
def test_duplicate_lesson_ignored(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "same")
    memory.add_lesson(path, "same")
    assert memory.load_lessons(path) == ["same"]


# 5. Empty lessons are ignored.
def test_empty_lesson_ignored(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "   ")
    assert not path.exists()


# 6. Multi-line lessons are flattened to one line.
def test_lesson_flattened_to_one_line(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "line one\nline two")
    assert memory.load_lessons(path) == ["line one line two"]


# 7. Long lessons are cut to the lesson limit.
def test_long_lesson_truncated(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "x" * 1000)
    assert len(memory.load_lessons(path)[0]) == memory.MAX_LESSON_CHARS


# 8. Only the newest 25 lessons are kept.
def test_lessons_capped_at_limit(tmp_path):
    path = tmp_path / "memory.md"
    for i in range(40):
        memory.add_lesson(path, f"lesson {i}")
    lessons = memory.load_lessons(path)
    assert len(lessons) == memory.MAX_LESSONS
    assert lessons[-1] == "lesson 39"
    assert lessons[0] == "lesson 15"


# 9. Run log keeps only the newest 15 entries.
def test_run_log_capped(tmp_path):
    path = tmp_path / "memory.md"
    for i in range(20):
        memory.add_run(path, f"task {i}", "success", "ok", timestamp="2025-01-01T00:00:00Z")
    runs = [line for line in read(path).splitlines() if line.startswith("- ")]
    assert len(runs) == memory.MAX_RUNS
    assert "task 19" in runs[-1]


# 10. A run entry includes timestamp, status, task and summary.
def test_run_entry_format(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_run(path, "build site", "success", "done", timestamp="2025-02-03T04:05:06Z")
    line = [l for l in read(path).splitlines() if "build site" in l][0]
    assert "2025-02-03T04:05:06Z" in line
    assert "success" in line
    assert "done" in line


# 11. Long task text is shortened in the run log.
def test_run_task_truncated(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_run(path, "t" * 500, "success", "ok", timestamp="2025-01-01T00:00:00Z")
    line = [l for l in read(path).splitlines() if l.startswith("- ")][0]
    assert "t" * (memory.MAX_TASK_CHARS + 1) not in line


# 12. Long summaries are shortened in the run log.
def test_run_summary_truncated(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_run(path, "task", "success", "s" * 800, timestamp="2025-01-01T00:00:00Z")
    line = [l for l in read(path).splitlines() if l.startswith("- ")][0]
    assert "s" * (memory.MAX_SUMMARY_CHARS + 1) not in line


# 13. Adding runs does not remove existing lessons.
def test_runs_do_not_drop_lessons(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "keep me")
    memory.add_run(path, "task", "success", "ok")
    assert memory.load_lessons(path) == ["keep me"]


# 14. Adding a lesson does not remove the run log.
def test_lessons_do_not_drop_runs(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_run(path, "task-a", "success", "ok", timestamp="2025-01-01T00:00:00Z")
    memory.add_lesson(path, "new lesson")
    assert "task-a" in read(path)


# 15. Unknown sections are preserved as written.
def test_unknown_section_preserved(tmp_path):
    path = tmp_path / "memory.md"
    path.write_text("# Agent Memory\n\n## Notes\nhand written note\n\n## Lessons\n- a\n", encoding="utf-8")
    memory.add_lesson(path, "b")
    text = read(path)
    assert "## Notes" in text
    assert "hand written note" in text


# 16. Preamble text is preserved.
def test_preamble_preserved(tmp_path):
    path = tmp_path / "memory.md"
    path.write_text("# Agent Memory\nCustom intro line\n\n## Lessons\n", encoding="utf-8")
    memory.add_lesson(path, "x")
    assert "Custom intro line" in read(path)


# 17. A file with an empty preamble gets the default one.
def test_empty_preamble_gets_default(tmp_path):
    path = tmp_path / "memory.md"
    path.write_text("\n\n## Lessons\n- old\n", encoding="utf-8")
    memory.add_lesson(path, "new")
    assert read(path).startswith("# Agent Memory")


# 18. Saved files end with a newline.
def test_saved_file_ends_with_newline(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "x")
    assert read(path).endswith("\n")


# 19. Saving twice does not grow blank lines.
def test_save_is_stable(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "x")
    first = read(path)
    memory.add_lesson(path, "x")
    assert read(path) == first


# 20. Corrupt-looking bullets (not starting with "- ") are ignored.
def test_non_bullet_lines_ignored(tmp_path):
    path = tmp_path / "memory.md"
    path.write_text("## Lessons\nplain text\n- real\n", encoding="utf-8")
    assert memory.load_lessons(path) == ["real"]


# 21. The run log is written under its own section heading.
def test_run_log_heading_written(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_run(path, "t", "success", "ok", timestamp="2025-01-01T00:00:00Z")
    assert "## Run log" in read(path)


# 22. Creating parent directories is supported.
def test_creates_parent_dirs(tmp_path):
    path = tmp_path / "nested" / "memory.md"
    memory.add_lesson(path, "x")
    assert path.exists()


# 23. The default timestamp is UTC ISO format.
def test_default_timestamp_is_utc_iso(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_run(path, "t", "success", "ok")
    line = [l for l in read(path).splitlines() if l.startswith("- ")][0]
    assert "T" in line and line.split("|")[0].strip().endswith("Z")


# 24. Lesson with pipes and special characters is stored intact.
def test_lesson_special_characters(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "use a | b & c > d")
    assert memory.load_lessons(path) == ["use a | b & c > d"]


# 25. Unicode lessons (Hindi/emoji) are stored intact.
def test_unicode_lesson(tmp_path):
    path = tmp_path / "memory.md"
    memory.add_lesson(path, "हिंदी सबक 🚀")
    assert memory.load_lessons(path) == ["हिंदी सबक 🚀"]
