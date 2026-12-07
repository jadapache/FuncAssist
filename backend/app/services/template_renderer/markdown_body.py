"""Writes markdown into a corporate .docx with the template's own styles (headings, lists, tables).

The generated document then keeps the template's fonts, colors, margins, headers and footers instead of
the look of the built-in builders.
"""

from __future__ import annotations

import re
from typing import Optional

from docx.document import Document as DocxDocument
from docx.text.paragraph import Paragraph

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^[-*+]\s+(?:\[[ xX]\]\s+)?(.*)$")
_NUMBERED = re.compile(r"^\d+[.)]\s+(.*)$")
_TABLE_SEPARATOR = re.compile(r"^\|[\s\-:|]+\|$")
_BOLD = re.compile(r"(\*\*.+?\*\*)")

CONTENT_KEYS = ("content", "markdown")


def _style(doc: DocxDocument, name: str) -> Optional[str]:
    """The style name when the template defines it, else None (python-docx fails on unknown styles)."""
    try:
        doc.styles[name]
        return name
    except KeyError:
        return None


def _add_runs(paragraph: Paragraph, text: str, bold: bool = False) -> None:
    for part in _BOLD.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            paragraph.add_run(part[2:-2]).bold = True
        else:
            run = paragraph.add_run(part)
            if bold:
                run.bold = True


class _Writer:
    def __init__(self, doc: DocxDocument) -> None:
        self.doc = doc
        self.table_rows: list[list[str]] = []
        self.in_code = False

    def write(self, markdown: str) -> None:
        for line in markdown.splitlines():
            self._line(line)
        self._flush_table()

    def _paragraph(self, text: str, style_name: str | None = None, bold: bool = False) -> None:
        style = _style(self.doc, style_name) if style_name else None
        paragraph = self.doc.add_paragraph(style=style)
        _add_runs(paragraph, text, bold=bold or (style_name is not None and style is None and "Heading" in style_name))

    def _line(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith("```"):
            self.in_code = not self.in_code
            return
        if self.in_code:
            self.doc.add_paragraph(line)
            return
        if stripped.startswith("|") and stripped.endswith("|"):
            if not _TABLE_SEPARATOR.match(stripped):
                self.table_rows.append([c.strip() for c in stripped.split("|")[1:-1]])
            return
        self._flush_table()
        if stripped:
            self._block(stripped)

    def _block(self, text: str) -> None:
        heading = _HEADING.match(text)
        if heading:
            level = min(len(heading.group(1)), 9)
            self._paragraph(heading.group(2), f"Heading {level}")
            return
        bullet = _BULLET.match(text)
        if bullet:
            self._paragraph(bullet.group(1), "List Bullet")
            return
        numbered = _NUMBERED.match(text)
        if numbered:
            self._paragraph(numbered.group(1), "List Number")
            return
        if text.startswith("> "):
            self._paragraph(text[2:], "Quote")
            return
        self._paragraph(text)

    def _flush_table(self) -> None:
        rows, self.table_rows = self.table_rows, []
        if not rows:
            return
        width = max(len(r) for r in rows)
        table = self.doc.add_table(rows=len(rows), cols=width)
        style = _style(self.doc, "Table Grid")
        if style:
            table.style = style
        for i, row in enumerate(rows):
            for j in range(width):
                cell = table.cell(i, j)
                _add_runs(cell.paragraphs[0], row[j] if j < len(row) else "", bold=i == 0)


def _content_anchor(doc: DocxDocument) -> Optional[Paragraph]:
    """The body paragraph that is only a {{content}} or {{markdown}} placeholder, if the template has one."""
    marks = {f"{{{{{key}}}}}" for key in CONTENT_KEYS}
    return next((p for p in doc.paragraphs if p.text.strip() in marks), None)


def _drop_sample_body(doc: DocxDocument) -> None:
    """Remove the template's sample sections (from its first heading on), keeping any cover before it."""
    first_heading = next((p for p in doc.paragraphs if (p.style.name or "").startswith(("Heading", "Título"))), None)
    if first_heading is None:
        return
    body = doc.element.body
    children = list(body.iterchildren())
    start = children.index(first_heading._p)
    for element in children[start:]:
        if not element.tag.endswith("}sectPr"):  # the last section's page setup stays
            body.remove(element)


def write_markdown_body(doc: DocxDocument, markdown: str, had_placeholders: bool) -> None:
    """Put the markdown into the template: at its {{content}} placeholder when it has one; otherwise in place
    of its sample sections (a template without placeholders), or after its filled fields."""
    anchor = _content_anchor(doc)
    if anchor is None and not had_placeholders:
        _drop_sample_body(doc)

    body = doc.element.body
    existing = set(body.iterchildren())  # holding the proxies keeps their identity stable in lxml
    _Writer(doc).write(markdown)
    if anchor is None:
        return
    # The writer appended its elements at the end of the body; move them to the placeholder, in order.
    new_elements = [el for el in body.iterchildren() if el not in existing]
    for element in new_elements:
        anchor._p.addprevious(element)
    body.remove(anchor._p)
