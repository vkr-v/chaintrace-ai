"""Minimal PDF writer — pure standard library, no dependencies.

Why this exists: no PDF library (reportlab / weasyprint / fpdf) is installed, and
the prototype's hard rule is zero external dependencies. This emits a valid
PDF 1.4 document using only the 14 built-in Type1 fonts, which every reader
supports without embedding.

Deliberately small: text lines, headings, key/value rows, simple tables, rules
and page breaks. That is everything an investigation report needs. It is not a
general layout engine.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------- geometry ---
PAGE_WIDTH = 595.28          # A4 portrait, points
PAGE_HEIGHT = 841.89
MARGIN_X = 42.0
MARGIN_TOP = 52.0
MARGIN_BOTTOM = 48.0

FONT_REGULAR = "F1"          # Helvetica
FONT_BOLD = "F2"             # Helvetica-Bold
FONT_MONO = "F3"             # Courier

#: Average glyph width as a fraction of font size, used for wrapping. Helvetica
#: is proportional so this is an approximation; Courier is exactly 0.6.
_WIDTH_FACTOR = {FONT_REGULAR: 0.50, FONT_BOLD: 0.53, FONT_MONO: 0.60}


def _escape(text: str) -> str:
    """Escape a string for a PDF literal string."""
    return (
        str(text)
        .replace("\\", r"\\")
        .replace("(", r"\(")
        .replace(")", r"\)")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _latin1(text: str) -> str:
    """The built-in fonts are Latin-1; replace anything outside it."""
    replacements = {
        "\u2192": "->", "\u2190": "<-", "\u2013": "-", "\u2014": "-",
        "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
        "\u2026": "...", "\u2260": "!=", "\u2265": ">=", "\u2264": "<=",
        "\u00b7": "-", "\u2022": "*", "\u2713": "[x]", "\u00a0": " ",
        "\u25b8": ">", "\u2500": "-",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return text.encode("latin-1", "replace").decode("latin-1")


def text_width(text: str, size: float, font: str = FONT_REGULAR) -> float:
    return len(text) * size * _WIDTH_FACTOR.get(font, 0.5)


def wrap(text: str, size: float, max_width: float, font: str = FONT_REGULAR) -> List[str]:
    """Greedy word wrap. Long unbreakable tokens (hashes) are hard-split."""
    text = _latin1(str(text or ""))
    if not text:
        return [""]
    limit = max(4, int(max_width / (size * _WIDTH_FACTOR.get(font, 0.5))))
    lines: List[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            lines.append(current)
        while len(word) > limit:
            lines.append(word[:limit])
            word = word[limit:]
        current = word
    if current:
        lines.append(current)
    return lines or [""]


class PDFBuilder:
    """Builds a single PDF document as a stream of drawing operations."""

    def __init__(self, title: str = "", author: str = "", subject: str = "") -> None:
        self.title = _latin1(title)
        self.author = _latin1(author)
        self.subject = _latin1(subject)
        self._pages: List[List[str]] = []
        self._ops: List[str] = []
        self._y = PAGE_HEIGHT - MARGIN_TOP
        self._page_number = 1
        self._footer: Optional[str] = None

    # ------------------------------------------------------------ internals --
    @property
    def content_width(self) -> float:
        return PAGE_WIDTH - 2 * MARGIN_X

    def _emit(self, op: str) -> None:
        self._ops.append(op)

    def _need(self, height: float) -> None:
        """Start a new page when ``height`` will not fit."""
        if self._y - height < MARGIN_BOTTOM:
            self.page_break()

    def set_footer(self, text: str) -> None:
        self._footer = _latin1(text)

    def _draw_footer(self) -> None:
        if not self._footer:
            return
        self._emit("BT")
        self._emit("0.45 0.45 0.45 rg")
        self._emit(f"/{FONT_REGULAR} 7.5 Tf")
        self._emit(f"1 0 0 1 {MARGIN_X:.2f} {MARGIN_BOTTOM - 22:.2f} Tm")
        self._emit(f"({_escape(self._footer)}) Tj")
        self._emit("ET")
        label = f"Page {self._page_number}"
        self._emit("BT")
        self._emit("0.45 0.45 0.45 rg")
        self._emit(f"/{FONT_REGULAR} 7.5 Tf")
        x = PAGE_WIDTH - MARGIN_X - text_width(label, 7.5)
        self._emit(f"1 0 0 1 {x:.2f} {MARGIN_BOTTOM - 22:.2f} Tm")
        self._emit(f"({_escape(label)}) Tj")
        self._emit("ET")
        self._emit("0 0 0 rg")

    def page_break(self) -> None:
        self._draw_footer()
        self._pages.append(self._ops)
        self._ops = []
        self._y = PAGE_HEIGHT - MARGIN_TOP
        self._page_number += 1

    # -------------------------------------------------------------- drawing --
    def space(self, height: float = 8.0) -> None:
        self._y -= height

    def rule(self, thickness: float = 0.6, colour: Tuple[float, float, float] = (0.75, 0.75, 0.75)) -> None:
        self._need(thickness + 6)
        r, g, b = colour
        self._emit(f"{r:.3f} {g:.3f} {b:.3f} RG")
        self._emit(f"{thickness:.2f} w")
        self._emit(f"{MARGIN_X:.2f} {self._y:.2f} m {PAGE_WIDTH - MARGIN_X:.2f} {self._y:.2f} l S")
        self._y -= 8

    def text(
        self,
        content: str,
        size: float = 9.5,
        font: str = FONT_REGULAR,
        colour: Tuple[float, float, float] = (0.1, 0.1, 0.1),
        leading: Optional[float] = None,
        indent: float = 0.0,
    ) -> None:
        leading = leading or size * 1.38
        for line in wrap(content, size, self.content_width - indent, font):
            self._need(leading)
            r, g, b = colour
            self._emit("BT")
            self._emit(f"{r:.3f} {g:.3f} {b:.3f} rg")
            self._emit(f"/{font} {size:.2f} Tf")
            self._emit(f"1 0 0 1 {MARGIN_X + indent:.2f} {self._y - size:.2f} Tm")
            self._emit(f"({_escape(line)}) Tj")
            self._emit("ET")
            self._y -= leading
        self._emit("0 0 0 rg")

    def title_block(self, title: str, subtitle: str = "") -> None:
        self.text(title, size=17, font=FONT_BOLD, colour=(0.05, 0.18, 0.32))
        if subtitle:
            self.text(subtitle, size=8.5, colour=(0.38, 0.38, 0.38))
        self.space(4)
        self.rule(1.1, (0.05, 0.35, 0.28))

    def heading(self, text: str, size: float = 11.0) -> None:
        self._need(size * 3)
        self.space(6)
        self.text(text.upper(), size=size, font=FONT_BOLD, colour=(0.05, 0.35, 0.28))
        self.rule(0.5, (0.80, 0.85, 0.83))

    def banner(self, text: str, kind: str = "warn") -> None:
        """A filled callout box. ``kind``: warn | info | danger | note."""
        palette = {
            "warn": ((1.0, 0.96, 0.86), (0.62, 0.42, 0.05)),
            "info": ((0.90, 0.96, 1.0), (0.10, 0.32, 0.55)),
            "danger": ((1.0, 0.91, 0.91), (0.62, 0.10, 0.10)),
            "note": ((0.95, 0.92, 1.0), (0.35, 0.20, 0.55)),
        }
        fill, ink = palette.get(kind, palette["warn"])
        lines = wrap(text, 8.5, self.content_width - 16, FONT_BOLD)
        height = len(lines) * 11.5 + 12
        self._need(height + 8)
        fr, fg, fb = fill
        self._emit(f"{fr:.3f} {fg:.3f} {fb:.3f} rg")
        self._emit(
            f"{MARGIN_X:.2f} {self._y - height:.2f} {self.content_width:.2f} {height:.2f} re f"
        )
        y = self._y - 12
        for line in lines:
            r, g, b = ink
            self._emit("BT")
            self._emit(f"{r:.3f} {g:.3f} {b:.3f} rg")
            self._emit(f"/{FONT_BOLD} 8.5 Tf")
            self._emit(f"1 0 0 1 {MARGIN_X + 8:.2f} {y:.2f} Tm")
            self._emit(f"({_escape(line)}) Tj")
            self._emit("ET")
            y -= 11.5
        self._emit("0 0 0 rg")
        self._y -= height + 8

    def key_values(self, rows: List[Tuple[str, Any]], key_width: float = 150.0) -> None:
        for key, value in rows:
            value_lines = wrap(
                "-" if value in (None, "") else str(value),
                9.0, self.content_width - key_width, FONT_REGULAR,
            )
            self._need(len(value_lines) * 12.4)
            top = self._y
            self._emit("BT")
            self._emit("0.35 0.35 0.35 rg")
            self._emit(f"/{FONT_BOLD} 8.5 Tf")
            self._emit(f"1 0 0 1 {MARGIN_X:.2f} {top - 9:.2f} Tm")
            self._emit(f"({_escape(_latin1(str(key)))}) Tj")
            self._emit("ET")
            y = top
            for line in value_lines:
                self._emit("BT")
                self._emit("0.08 0.08 0.08 rg")
                self._emit(f"/{FONT_REGULAR} 9.0 Tf")
                self._emit(f"1 0 0 1 {MARGIN_X + key_width:.2f} {y - 9:.2f} Tm")
                self._emit(f"({_escape(line)}) Tj")
                self._emit("ET")
                y -= 12.4
            self._y = min(top - 12.4, y)
        self._emit("0 0 0 rg")
        self.space(2)

    def table(
        self,
        headers: List[str],
        rows: List[List[Any]],
        widths: Optional[List[float]] = None,
        size: float = 8.2,
        highlight_first_row: bool = False,
    ) -> None:
        columns = len(headers)
        if not widths:
            widths = [self.content_width / columns] * columns
        scale = self.content_width / sum(widths)
        widths = [w * scale for w in widths]
        line_height = size * 1.42

        def draw_row(cells: List[Any], bold: bool, shade: Optional[Tuple[float, float, float]]) -> None:
            wrapped = [
                wrap("-" if c in (None, "") else str(c), size, width - 8,
                     FONT_BOLD if bold else FONT_REGULAR)
                for c, width in zip(cells, widths)
            ]
            height = max(len(w) for w in wrapped) * line_height + 4
            self._need(height)
            if shade:
                r, g, b = shade
                self._emit(f"{r:.3f} {g:.3f} {b:.3f} rg")
                self._emit(
                    f"{MARGIN_X:.2f} {self._y - height:.2f} "
                    f"{self.content_width:.2f} {height:.2f} re f"
                )
            x = MARGIN_X
            for lines, width in zip(wrapped, widths):
                y = self._y - size - 1
                for line in lines:
                    self._emit("BT")
                    self._emit("0.08 0.08 0.08 rg" if not bold else "0.20 0.20 0.20 rg")
                    self._emit(f"/{FONT_BOLD if bold else FONT_REGULAR} {size:.2f} Tf")
                    self._emit(f"1 0 0 1 {x + 4:.2f} {y:.2f} Tm")
                    self._emit(f"({_escape(line)}) Tj")
                    self._emit("ET")
                    y -= line_height
                x += width
            self._y -= height
            self._emit("0.85 0.85 0.85 RG")
            self._emit("0.4 w")
            self._emit(
                f"{MARGIN_X:.2f} {self._y:.2f} m {PAGE_WIDTH - MARGIN_X:.2f} {self._y:.2f} l S"
            )

        draw_row(headers, True, (0.93, 0.95, 0.94))
        for index, row in enumerate(rows):
            shade = (0.96, 0.99, 0.97) if (highlight_first_row and index == 0) else None
            draw_row(list(row), False, shade)
        self._emit("0 0 0 rg")
        self.space(6)

    def bullets(self, items: List[str], size: float = 8.8) -> None:
        for item in items:
            lines = wrap(item, size, self.content_width - 16, FONT_REGULAR)
            for position, line in enumerate(lines):
                self._need(size * 1.4)
                prefix = "-  " if position == 0 else "   "
                self._emit("BT")
                self._emit("0.10 0.10 0.10 rg")
                self._emit(f"/{FONT_REGULAR} {size:.2f} Tf")
                self._emit(f"1 0 0 1 {MARGIN_X + 6:.2f} {self._y - size:.2f} Tm")
                self._emit(f"({_escape(prefix + line)}) Tj")
                self._emit("ET")
                self._y -= size * 1.4
        self.space(3)

    # ---------------------------------------------------------------- output --
    def build(self) -> bytes:
        """Serialise to PDF bytes."""
        self._draw_footer()
        pages = self._pages + ([self._ops] if self._ops else [])
        if not pages:
            pages = [[]]

        objects: List[bytes] = []

        def add(body: bytes) -> int:
            objects.append(body)
            return len(objects)          # 1-based object number

        font_ids = {
            FONT_REGULAR: add(
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                b"/Encoding /WinAnsiEncoding >>"
            ),
            FONT_BOLD: add(
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
                b"/Encoding /WinAnsiEncoding >>"
            ),
            FONT_MONO: add(
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier "
                b"/Encoding /WinAnsiEncoding >>"
            ),
        }
        resources = add(
            (
                "<< /Font << "
                + " ".join(f"/{name} {oid} 0 R" for name, oid in font_ids.items())
                + " >> >>"
            ).encode("latin-1")
        )

        # Reserve the Pages object number so Kids can reference page objects.
        pages_obj = add(b"")             # placeholder, filled below
        page_ids: List[int] = []
        for ops in pages:
            stream = "\n".join(ops).encode("latin-1", "replace")
            content_id = add(
                b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
                + stream + b"\nendstream"
            )
            page_ids.append(
                add(
                    (
                        f"<< /Type /Page /Parent {pages_obj} 0 R "
                        f"/MediaBox [0 0 {PAGE_WIDTH:.2f} {PAGE_HEIGHT:.2f}] "
                        f"/Resources {resources} 0 R /Contents {content_id} 0 R >>"
                    ).encode("latin-1")
                )
            )

        objects[pages_obj - 1] = (
            "<< /Type /Pages /Count "
            + str(len(page_ids))
            + " /Kids ["
            + " ".join(f"{pid} 0 R" for pid in page_ids)
            + "] >>"
        ).encode("latin-1")

        info = add(
            (
                "<< /Title (" + _escape(self.title) + ") "
                "/Author (" + _escape(self.author) + ") "
                "/Subject (" + _escape(self.subject) + ") "
                "/Creator (ChainTrace AI) /Producer (ChainTrace AI PDF writer) >>"
            ).encode("latin-1")
        )
        catalog = add(f"<< /Type /Catalog /Pages {pages_obj} 0 R >>".encode("latin-1"))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: List[int] = []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"

        xref_at = len(out)
        out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n"
        out += b"0000000000 65535 f \n"
        for offset in offsets:
            out += f"{offset:010d} 00000 n \n".encode()
        out += (
            b"trailer\n<< /Size " + str(len(objects) + 1).encode()
            + b" /Root " + str(catalog).encode() + b" 0 R"
            + b" /Info " + str(info).encode() + b" 0 R >>\n"
            + b"startxref\n" + str(xref_at).encode() + b"\n%%EOF\n"
        )
        return bytes(out)
