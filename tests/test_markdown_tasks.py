"""Parser tests for the bundled markdown task importer."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_PATH = ROOT / "plugins" / "markdown_tasks" / "plugin.py"


def _load_importer():
    spec = importlib.util.spec_from_file_location("markdown_tasks_test_plugin", PLUGIN_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.IMPORTER


IMPORTER = _load_importer()


def parse(text: str, **options):
    merged = {"mode": "auto", "heading_level": "2"}
    merged.update(options)
    return IMPORTER.parse(text, filename="plan.md", options=merged)


def test_auto_prefers_checkboxes_over_numbered_and_headings():
    text = """# Plan

## Section

- [ ] First checkbox
- [ ] Second checkbox

1. Numbered item
"""
    tasks = parse(text)
    assert [task.title for task in tasks] == ["First checkbox", "Second checkbox"]
    assert all(task.kind == "checkbox" for task in tasks)
    assert tasks[0].section == "Section"


def test_completed_tasks_are_marked_but_kept():
    tasks = parse("- [ ] Open\n- [x] Done\n- [X] Also done\n")
    assert [task.completed for task in tasks] == [False, True, True]
    assert [task.title for task in tasks] == ["Open", "Done", "Also done"]


def test_nested_checkboxes_stay_in_parent_body():
    text = """- [ ] Phase one
  - [ ] Child step

- [ ] Phase two
"""
    tasks = parse(text, mode="checkbox")
    assert [task.title for task in tasks] == ["Phase one", "Phase two"]
    assert "- [ ] Child step" in tasks[0].body


def test_indentation_is_relative_to_each_section():
    text = """- [ ] Top level

## Indented section

  - [ ] Indented task
"""
    tasks = parse(text, mode="checkbox")
    assert [task.title for task in tasks] == ["Top level", "Indented task"]


def test_fence_with_info_string_does_not_close_a_block():
    text = """- [ ] Real task

```md
```not-a-close
- [ ] Hidden task
```
"""
    tasks = parse(text, mode="checkbox")
    assert [task.title for task in tasks] == ["Real task"]
    assert "- [ ] Hidden task" in tasks[0].body


def test_whole_document_mode_keeps_code_only_documents():
    text = """```md
# Not a heading
- [ ] Not a task
```
"""
    tasks = parse(text, mode="auto")
    assert len(tasks) == 1
    assert tasks[0].kind == "document"
    assert "# Not a heading" in tasks[0].body


def test_fenced_code_is_ignored_for_detection():
    text = """- [ ] Real task

```md
- [ ] Not a task
```
"""
    tasks = parse(text, mode="checkbox")
    assert [task.title for task in tasks] == ["Real task"]
    assert "- [ ] Not a task" in tasks[0].body


def test_front_matter_is_ignored():
    text = """---
title: Plan
---
# Plan

- [ ] Task
"""
    tasks = parse(text, mode="checkbox")
    assert [task.title for task in tasks] == ["Task"]
    assert "title: Plan" not in tasks[0].body


def test_numbered_mode_uses_top_level_items():
    text = """1. First
   Detail for first.

2) Second
   - nested bullet
"""
    tasks = parse(text, mode="numbered")
    assert [task.title for task in tasks] == ["First", "Second"]
    assert tasks[0].kind == "numbered"
    assert "Detail for first." in tasks[0].body
    assert "- nested bullet" in tasks[1].body


def test_sections_include_subsections_in_body():
    text = """# Plan

## Phase one

Intro.

### Detail

More.

## Phase two

Done.
"""
    tasks = parse(text, mode="sections")
    assert [task.title for task in tasks] == ["Phase one", "Phase two"]
    assert tasks[0].section == "Plan"
    assert "### Detail" in tasks[0].body
    assert tasks[1].body == "Done."


def test_sections_can_split_h2_and_h3():
    text = """## Phase one

Intro.

### Step one

Do it.

### Step two

Do that.

## Phase two

Done.
"""
    tasks = parse(text, mode="sections", heading_level="2-3")
    assert [task.title for task in tasks] == ["Phase one", "Step one", "Step two", "Phase two"]
    assert tasks[0].body == "Intro."
    assert tasks[1].body == "Do it."


def test_sections_fall_back_to_h3_when_no_h2():
    text = """# Plan

### Step one

A.

### Step two

B.
"""
    tasks = parse(text, mode="sections")
    assert [task.title for task in tasks] == ["Step one", "Step two"]


def test_whole_document_fallback_removes_first_h1():
    text = """# My plan

Some context.

- not checked
"""
    tasks = parse(text, mode="auto")
    assert len(tasks) == 1
    assert tasks[0].kind == "document"
    assert tasks[0].title == "My plan"
    assert tasks[0].body == "Some context.\n\n- not checked"


def test_crlf_is_normalized():
    tasks = parse("- [ ] One\r\n  Body\r\n- [ ] Two\r\n", mode="checkbox")
    assert [task.title for task in tasks] == ["One", "Two"]
    assert tasks[0].body == "Body"


def test_trailing_newline_does_not_add_a_phantom_line():
    tasks = parse("- [ ] One\n- [ ] Two\n", mode="checkbox")
    assert [(task.start_line, task.end_line) for task in tasks] == [(1, 1), (2, 2)]
    tasks = parse("- [ ] One\n- [ ] Two", mode="checkbox")
    assert [(task.start_line, task.end_line) for task in tasks] == [(1, 1), (2, 2)]


def test_body_indentation_is_removed():
    text = """- [ ] Task
  First paragraph.

  ```md
  code
  ```
"""
    tasks = parse(text, mode="checkbox")
    assert tasks[0].body == "First paragraph.\n\n```md\ncode\n```"


def test_empty_source_has_no_tasks():
    assert parse("   \n\n") == []


def test_empty_checkbox_title_gets_a_fallback():
    tasks = parse("- [ ]\n- [ ] Real\n", mode="checkbox")
    assert [task.title for task in tasks] == ["Task 1", "Real"]


def test_multiple_h1_headings_become_sections():
    text = """# One

A.

# Two

B.
"""
    tasks = parse(text, mode="auto")
    assert [task.title for task in tasks] == ["One", "Two"]
