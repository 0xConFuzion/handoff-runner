"""Bundled markdown task importer.

The importer only parses text. Handoff Runner's core renders the files, chooses
safe names, writes them into the handoff folder, and updates the queue.
"""
from __future__ import annotations

import re
from pathlib import Path

from handoff_runner.plugin_api import BaseImporter, ParsedTask

CHECKBOX_RE = re.compile(
    r"^(?P<indent>[ \t]*)[-*+][ \t]+\[(?P<mark>[ xX])\][ \t]*(?P<title>.*)$"
)
NUMBERED_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<number>\d{1,3})[.)][ \t]+(?P<title>.*)$"
)
HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$")
FENCE_RE = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
FRONT_MATTER_RE = re.compile(r"^(---|\.\.\.)[ \t]*$")

def _indent_width(indent: str) -> int:
    return sum(4 if character == "\t" else 1 for character in indent)


def _scan(lines: list[str]) -> tuple[set[int], int]:
    """Return protected line indexes (front matter, fenced code) and front matter end."""
    protected: set[int] = set()
    index = 0
    front_matter_end = 0
    if lines and FRONT_MATTER_RE.match(lines[0]):
        for candidate in range(1, len(lines)):
            if FRONT_MATTER_RE.match(lines[candidate]):
                protected.update(range(0, candidate + 1))
                front_matter_end = candidate + 1
                index = candidate + 1
                break

    fence = ""
    fence_length = 0
    while index < len(lines):
        match = FENCE_RE.match(lines[index])
        if fence:
            protected.add(index)
            if (
                match
                and match.group("fence")[0] == fence
                and len(match.group("fence")) >= fence_length
                and not match.group("info").strip()
            ):
                fence = ""
                fence_length = 0
            index += 1
            continue
        if match:
            fence = match.group("fence")[0]
            fence_length = len(match.group("fence"))
            protected.add(index)
        index += 1
    return protected, front_matter_end


def _headings(lines: list[str], protected: set[int]) -> list[tuple[int, int, str]]:
    output: list[tuple[int, int, str]] = []
    for index, line in enumerate(lines):
        if index in protected:
            continue
        match = HEADING_RE.match(line)
        if not match:
            continue
        title = match.group("title").strip()
        if title:
            output.append((index, len(match.group("hashes")), title))
    return output


def _strip_indent(line: str, width: int) -> str:
    if not width or not line.strip():
        return line
    consumed = 0
    index = 0
    while index < len(line) and consumed < width and line[index] in {" ", "\t"}:
        consumed += 4 if line[index] == "\t" else 1
        index += 1
    return line[index:]


def _trim_body(lines: list[str], start: int, end: int, indent: int = 0) -> str:
    if start >= len(lines) or end < start:
        return ""
    body = lines[start : end + 1]
    first = 0
    last = len(body) - 1
    while first <= last and not body[first].strip():
        first += 1
    while last >= first and not body[last].strip():
        last -= 1
    if first > last:
        return ""
    return "\n".join(_strip_indent(line, indent) for line in body[first : last + 1])


def _list_tasks(
    lines: list[str],
    protected: set[int],
    headings: list[tuple[int, int, str]],
    pattern: re.Pattern[str],
    kind: str,
) -> list[ParsedTask]:
    candidates: list[tuple[int, re.Match[str], int, str, int, int]] = []
    heading_position = 0
    section = ""
    section_level = 0
    section_key = -1
    for index, line in enumerate(lines):
        while (
            heading_position < len(headings)
            and headings[heading_position][0] < index
        ):
            section_key, section_level, section = headings[heading_position]
            heading_position += 1
        if index in protected:
            continue
        match = pattern.match(line)
        if not match:
            continue
        candidates.append(
            (
                index,
                match,
                _indent_width(match.group("indent")),
                section,
                section_level,
                section_key,
            )
        )
    if not candidates:
        return []

    # Indentation is relative to its section: a checklist indented under one
    # heading should not be treated as nested just because another section
    # starts at column zero.
    base_indent: dict[int, int] = {}
    for _index, _match, indent, _section, _level, key in candidates:
        base_indent[key] = min(base_indent.get(key, indent), indent)
    task_rows = [
        item for item in candidates if item[2] == base_indent[item[5]]
    ]
    task_indexes = [item[0] for item in task_rows]
    tasks: list[ParsedTask] = []
    heading_index_position = 0
    for position, (index, match, item_indent, section, section_level, _key) in enumerate(task_rows):
        next_task = task_indexes[position + 1] if position + 1 < len(task_indexes) else len(lines)
        stop = next_task
        while (
            heading_index_position < len(headings)
            and headings[heading_index_position][0] <= index
        ):
            heading_index_position += 1
        scan = heading_index_position
        limit = section_level or 2
        while scan < len(headings):
            heading_index, heading_level, _title = headings[scan]
            if heading_index >= stop:
                break
            if heading_level <= limit:
                stop = heading_index
                break
            scan += 1
        body = _trim_body(lines, index + 1, stop - 1, item_indent + 2)
        title = match.group("title").strip() or f"Task {position + 1}"
        tasks.append(
            ParsedTask(
                index=position,
                title=title,
                body=body,
                start_line=index + 1,
                end_line=max(index + 1, stop),
                kind=kind,
                completed=match.groupdict().get("mark") in {"x", "X"},
                section=section,
            )
        )
    return tasks


def _configured_levels(options: dict) -> set[int]:
    value = str(options.get("heading_level") or "2").strip().lower()
    if value in {"2", "h2"}:
        return {2}
    if value in {"2-3", "h2-h3", "2..3"}:
        return {2, 3}
    if value in {"1-3", "h1-h3"}:
        return {1, 2, 3}
    if value in {"any", "all", "1-6"}:
        return {1, 2, 3, 4, 5, 6}
    try:
        return {max(1, min(6, int(value.lstrip("h"))))}
    except ValueError:
        return {2}


def _section_levels(options: dict, headings: list[tuple[int, int, str]]) -> set[int]:
    levels = _configured_levels(options)
    available = {level for _index, level, _title in headings}
    if available & levels:
        return levels
    higher = {level for level in available if level >= 2}
    if higher:
        return {min(higher)}
    h1s = [item for item in headings if item[1] == 1]
    if len(h1s) > 1:
        return {1}
    return set()


def _heading_tasks(
    lines: list[str],
    headings: list[tuple[int, int, str]],
    levels: set[int],
) -> list[ParsedTask]:
    rows: list[tuple[int, int, int, str]] = []
    for heading_position, (index, level, title) in enumerate(headings):
        if level in levels:
            rows.append((heading_position, index, level, title))
    if not rows:
        return []

    parent_titles: list[str] = []
    stack: list[tuple[int, str]] = []
    for _index, level, title in headings:
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent_titles.append(stack[-1][1] if stack else "")
        stack.append((level, title))

    next_lower: list[int] = [len(lines)] * len(headings)
    stack_indexes: list[int] = []
    for heading_position in range(len(headings) - 1, -1, -1):
        level = headings[heading_position][1]
        while stack_indexes and headings[stack_indexes[-1]][1] > level:
            stack_indexes.pop()
        if stack_indexes:
            next_lower[heading_position] = headings[stack_indexes[-1]][0]
        stack_indexes.append(heading_position)

    tasks: list[ParsedTask] = []
    for position, (heading_position, index, _level, title) in enumerate(rows):
        stop = next_lower[heading_position]
        if position + 1 < len(rows):
            stop = min(stop, rows[position + 1][1])
        body = _trim_body(lines, index + 1, stop - 1)
        tasks.append(
            ParsedTask(
                index=position,
                title=title,
                body=body,
                start_line=index + 1,
                end_line=max(index + 1, stop),
                kind="heading",
                section=parent_titles[heading_position],
            )
        )
    return tasks


def _document_task(
    lines: list[str],
    protected: set[int],
    front_matter_end: int,
    filename: str,
) -> list[ParsedTask]:
    body_lines = list(lines[front_matter_end:])
    if not any(line.strip() for line in body_lines):
        return []
    h1 = None
    for index, level, title in _headings(lines, protected):
        if level == 1:
            h1 = (index, title)
            break
    title = h1[1] if h1 else (Path(filename).stem or "Document")
    if h1:
        offset = h1[0] - front_matter_end
        if 0 <= offset < len(body_lines):
            body_lines.pop(offset)
    body = _trim_body(body_lines, 0, len(body_lines) - 1)
    return [
        ParsedTask(
            index=0,
            title=title,
            body=body,
            start_line=1,
            end_line=max(1, len(lines)),
            kind="document",
            section="",
        )
    ]


def _normalized_mode(options: dict) -> str:
    value = str(options.get("mode") or "auto").strip().lower()
    if value in {"checkbox", "checkboxes", "task", "tasks", "task-list"}:
        return "checkbox"
    if value in {"numbered", "number", "ordered", "ordered-list"}:
        return "numbered"
    if value in {"section", "sections", "heading", "headings"}:
        return "sections"
    if value in {"document", "whole", "whole-document", "file"}:
        return "document"
    return "auto"


class MarkdownTasksImporter(BaseImporter):
    id = "markdown-tasks"
    name = "Markdown Tasks"
    version = "1.0.0"
    description = "Split a markdown document into individual handoff tasks."
    config_schema = [
        {
            "key": "mode",
            "label": "Default detection",
            "type": "select",
            "default": "auto",
            "options": [
                {"value": "auto", "label": "Auto (checkboxes → numbered → sections)"},
                {"value": "checkbox", "label": "Checkboxes"},
                {"value": "numbered", "label": "Numbered list"},
                {"value": "sections", "label": "Sections (headings)"},
                {"value": "document", "label": "Whole document"},
            ],
        },
        {
            "key": "heading_level",
            "label": "Section heading level",
            "type": "select",
            "default": "2",
            "options": [
                {"value": "2", "label": "H2 (default)"},
                {"value": "2-3", "label": "H2 and H3"},
                {"value": "1-3", "label": "H1–H3"},
                {"value": "any", "label": "Any heading"},
            ],
        },
        {
            "key": "include_completed",
            "label": "Include completed tasks",
            "type": "switch",
            "default": "0",
        },
        {
            "key": "add_disabled",
            "label": "Add imported handoffs paused",
            "type": "switch",
            "default": "0",
        },
        {
            "key": "include_source",
            "label": "Add source and line numbers to handoffs",
            "type": "switch",
            "default": "1",
        },
        {
            "key": "filename_prefix",
            "label": "Filename prefix",
            "type": "text",
            "optional": True,
        },
        {
            "key": "allow_private_urls",
            "label": "Allow private-network URLs (unsafe)",
            "type": "switch",
            "default": "0",
        },
    ]

    def validate(self, options: dict) -> None:
        mode = _normalized_mode(options)
        if mode not in {"auto", "checkbox", "numbered", "sections", "document"}:
            raise ValueError("Unknown detection mode.")

    def parse(
        self,
        text: str,
        *,
        filename: str,
        options: dict,
    ) -> list[ParsedTask]:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.split("\n")
        if normalized.endswith("\n") and lines and lines[-1] == "":
            lines.pop()
        protected, front_matter_end = _scan(lines)
        headings = _headings(lines, protected)
        mode = _normalized_mode(options)

        if mode == "auto":
            checkbox_tasks = _list_tasks(lines, protected, headings, CHECKBOX_RE, "checkbox")
            if checkbox_tasks:
                return checkbox_tasks
            numbered_tasks = _list_tasks(lines, protected, headings, NUMBERED_RE, "numbered")
            if numbered_tasks:
                return numbered_tasks
            levels = _section_levels(options, headings)
            if levels:
                heading_tasks = _heading_tasks(lines, headings, levels)
                if heading_tasks:
                    return heading_tasks
            return _document_task(lines, protected, front_matter_end, filename)
        if mode == "checkbox":
            return _list_tasks(lines, protected, headings, CHECKBOX_RE, "checkbox")
        if mode == "numbered":
            return _list_tasks(lines, protected, headings, NUMBERED_RE, "numbered")
        if mode == "sections":
            levels = _section_levels(options, headings)
            return _heading_tasks(lines, headings, levels) if levels else []
        return _document_task(lines, protected, front_matter_end, filename)


IMPORTER = MarkdownTasksImporter()
