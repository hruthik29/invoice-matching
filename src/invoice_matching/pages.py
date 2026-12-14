"""Turn a file into pages of words, each with its place on the page.

PDFs usually carry their own text. Photos and scans go through OCR on this machine.
"""

from __future__ import annotations

import io
import math
import threading
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import pdfplumber
import pypdfium2
from PIL import Image, ImageOps

MAX_PAGES = 20
MAX_PIXELS = 40_000_000
_pdfium = threading.Lock()  # pdfium is not safe to use from two threads
_ocr_lock = threading.Lock()
_ocr: Any = None


class Unreadable(ValueError):
    """The file is not something we can open."""


@dataclass(frozen=True)
class Word:
    text: str
    page: int
    # Left, top, right, bottom, each from 0 to 1.
    box: tuple[float, float, float, float]


Row = list[Word]


@dataclass(frozen=True)
class Document:
    words: list[Word]
    pages: int
    # For pictures, how far each page was turned (degrees, anticlockwise) to make it upright.
    turns: tuple[float, ...] = ()

    @cached_property
    def rows(self) -> list[Row]:
        """The words as lines of text, each split into cells where there is a wide gap."""
        return [row for page in range(self.pages) for row in _rows([w for w in self.words if w.page == page])]

    def text(self) -> str:
        return "\n".join(f"{n}: {' | '.join(c.text for c in row)}" for n, row in enumerate(self.rows))


def open_document(data: bytes) -> Document:
    if data[:5] == b"%PDF-":
        return _pdf(data)
    words, turn = _read_image(load_image(data), 0)
    return Document(words, 1, (turn,))


def load_image(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in ("PNG", "JPEG"):
            raise Unreadable("only PDF, PNG and JPEG files can be read")
        if image.width * image.height > MAX_PIXELS:
            raise Unreadable("the picture is too large")
        return ImageOps.exif_transpose(image).convert("RGB")
    except Unreadable:
        raise
    except Exception as error:
        raise Unreadable("the file is damaged or not a picture") from error


def render(data: bytes, page: int, turn: float = 0, scale: float = 2.0) -> Image.Image:
    """One page as a picture, turned the same way as when it was read."""
    if data[:5] != b"%PDF-":
        return _turned(load_image(data), turn)
    with _pdfium:
        pdf = pypdfium2.PdfDocument(data)
        try:
            image: Image.Image = pdf[page].render(scale=scale).to_pil().convert("RGB")
            return _turned(image, turn)
        finally:
            pdf.close()


def _pdf(data: bytes) -> Document:
    words: list[Word] = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            count = len(pdf.pages)
            if count > MAX_PAGES:
                raise Unreadable(f"the file has {count} pages; the limit is {MAX_PAGES}")
            for number, page in enumerate(pdf.pages):
                for w in page.extract_words(use_text_flow=False, x_tolerance=1.5):
                    box = (w["x0"] / page.width, w["top"] / page.height,
                           w["x1"] / page.width, w["bottom"] / page.height)  # fmt: skip
                    words.append(Word(w["text"], number, box))
    except Unreadable:
        raise
    except Exception as error:
        raise Unreadable("the PDF is damaged or locked") from error
    if len(words) >= 10 * count:
        return Document(words, count)
    # A PDF that is really a picture of a page.
    scans = [_read_image(render(data, n, scale=2.5), n) for n in range(count)]
    return Document([w for found, _ in scans for w in found], count, tuple(turn for _, turn in scans))


def _read_image(image: Image.Image, page: int) -> tuple[list[Word], float]:
    global _ocr
    with _ocr_lock:
        if _ocr is None:
            from rapidocr import RapidOCR

            _ocr = RapidOCR(params={"Global.log_level": "error"})
        turn = _lean(image)
        image = _turned(image, turn)
        result = _run(image, find=True, read=True)
    if result.boxes is None:
        return [], turn
    width, height = image.size
    words = []
    for corners, text in zip(result.boxes, result.txts, strict=True):
        xs, ys = [float(c[0]) for c in corners], [float(c[1]) for c in corners]
        box = (min(xs) / width, min(ys) / height, max(xs) / width, max(ys) / height)
        words.append(Word(text, page, box))
    return words, turn


def _run(image: Image.Image, *, find: bool, read: bool) -> Any:
    # It remembers options from one call to the next, so always give all of them.
    return _ocr(_array(image), use_det=find, use_cls=False, use_rec=read)


def _lean(image: Image.Image) -> float:
    """How far to turn a photo so its text is level and the right way up."""
    boxes = _run(image, find=True, read=False).boxes
    if boxes is None:
        return 0
    # Each box's long side runs along its text.
    sides = []
    for a, b, _, d in boxes:
        across, down = (b[0] - a[0], b[1] - a[1]), (d[0] - a[0], d[1] - a[1])
        sides.append(across if math.hypot(*across) >= math.hypot(*down) else down)
    long = [(math.hypot(x, y), math.degrees(math.atan2(y, x))) for x, y in sides]
    long = sorted(long, reverse=True)[:15]
    upright = sum(size for size, angle in long if abs(angle) > 45) > sum(size for size, _ in long) / 2
    angles = sorted(angle for _, angle in long if (abs(angle) > 45) == upright)
    turn = angles[len(angles) // 2]
    if abs(turn) < 0.3:
        turn = 0
    level = _turned(image, turn)
    return turn + 180 if _upside_down(level) else turn


def _upside_down(image: Image.Image) -> bool:
    """Read the longest few pieces of text both ways up, and see which the reader is surer of."""
    boxes = _run(image, find=True, read=False).boxes
    if boxes is None:
        return False
    votes = 0.0
    for box in sorted(boxes, key=lambda b: b[0][0] - b[1][0])[:8]:
        xs, ys = [float(c[0]) for c in box], [float(c[1]) for c in box]
        piece = image.crop((int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))))
        for way, sign in ((piece, 1), (piece.rotate(180), -1)):
            scores = _run(way, find=False, read=True).scores
            votes += sign * float(scores[0]) if scores else 0
    return votes < 0


def _turned(image: Image.Image, turn: float) -> Image.Image:
    if not turn:
        return image
    return image.rotate(turn, expand=True, fillcolor=(255, 255, 255), resample=Image.Resampling.BICUBIC)


def _array(image: Image.Image) -> Any:
    import numpy as np

    return np.asarray(image)[:, :, ::-1]


def _rows(words: list[Word]) -> list[Row]:
    lines: list[list[Word]] = []
    for word in sorted(words, key=_middle):
        if lines:
            last = lines[-1]
            mean = sum(map(_middle, last)) / len(last)
            if abs(_middle(word) - mean) < 0.5 * min(_height(word), _height(last[0])):
                last.append(word)
                continue
        lines.append([word])
    return [_cells(sorted(line, key=lambda w: w.box[0])) for line in lines]


def _cells(line: list[Word]) -> Row:
    """Join words that sit a normal space apart."""
    cells: Row = []
    for word in line:
        # Both sizes are shares of the page, which is taller than wide, so this is about 0.7 of the text's
        # height. A space is 0.6 of it in typewriter fonts and less in others.
        if cells and word.box[0] - cells[-1].box[2] < _height(word):
            a = cells[-1]
            box = (a.box[0], min(a.box[1], word.box[1]), word.box[2], max(a.box[3], word.box[3]))
            cells[-1] = Word(f"{a.text} {word.text}", word.page, box)
        else:
            cells.append(word)
    return cells


def _middle(word: Word) -> float:
    return (word.box[1] + word.box[3]) / 2


def _height(word: Word) -> float:
    return word.box[3] - word.box[1]
