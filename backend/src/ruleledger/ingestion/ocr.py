"""Reading text from scanned pages and photos (OCR), locally, with Tesseract.

Rule documents often arrive as scans or phone photos. They are read on the worker with the
Tesseract and Poppler command-line tools (no cloud service, nothing leaves the worker), and the
recognised lines are turned into the same positioned text runs the PDF text layer produces, so
`pdf_layout.layout` finds headings, lists and tables the same way for both.

Every OCR'd block keeps its page's confidence, so reviewers and answers can show that a quote
was read from a scan. A page whose ink could not be read with enough confidence is refused
(`ocr_unreadable`): it goes to human review rather than into the knowledge base half-read.

Untrusted input is bounded: images are decoded by Pillow with a pixel ceiling and re-encoded as
plain greyscale PNG before Tesseract sees them; PDF pages are rasterised one at a time by
`pdftoppm` with a timeout; every subprocess has a timeout and no shell.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import io
import os
import re
import shutil
import statistics
import subprocess
import tempfile

from ruleledger.ingestion.blocks import ParseReviewRequired

MIN_CONFIDENCE = 45  # mean word confidence (0-100) below which a page is not trusted
MAX_PIXELS = 40_000_000  # about a 7000 x 5700 photo
MIN_SIDE = 64
RENDER_DPI = 200
DEFAULT_DPI = 200  # images without resolution metadata (phone photos): only relative sizes matter
INK_SHARE = 0.005  # share of dark pixels above which a page is not blank


@dataclass(frozen=True, slots=True)
class OcrLine:
    """One recognised line, in pixels (top-left origin): words, baseline, Tesseract's font-size estimate, confidence."""
    words: tuple[tuple[int, int, str, float], ...]  # (left, right, text, confidence) per word
    baseline: float
    x_size: float
    conf: float


@dataclass(frozen=True, slots=True)
class OcrPage:
    width: int
    height: int
    dpi: float
    lines: tuple[OcrLine, ...]
    inked: bool  # the image has visible marks, so an empty read is a failure rather than a blank page

    @property
    def confidence(self) -> int | None:
        """Mean word confidence, weighted by word length."""
        total = weight = 0.0
        for line in self.lines:
            n = sum(len(w[2]) for w in line.words)
            total += line.conf * n
            weight += n
        return round(total / weight) if weight else None


def _title(value: str) -> dict[str, list[str]]:
    return {part.split()[0]: part.split()[1:] for part in value.split(';') if part.split()}


class _Hocr(HTMLParser):
    """Collects ocr_line-like spans (line, header, caption, textfloat) and their ocrx_word spans."""
    LINES = {'ocr_line', 'ocr_header', 'ocr_caption', 'ocr_textfloat'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[OcrLine] = []
        self._line = None  # (baseline, x_size, words)
        self._word = None  # [left, right, conf, text]
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        kind, title = a.get('class') or '', _title(a.get('title') or '')
        if kind in self.LINES:
            self._close_line()
            x0, y0, x1, y1 = (int(v) for v in title['bbox'])
            offset = float(title.get('baseline', ['0', '0'])[1])
            height = y1 - y0
            # x_size is Tesseract's font-size estimate; it sometimes overshoots by 40% (a stray ascender estimate).
            # The ink box (ascender to descender) is never smaller than the type, so the smaller of the two is used.
            self._line = (y1 + offset, min(float(title.get('x_size', [height])[0]), float(height)), [])
        elif kind == 'ocrx_word' and self._line is not None:
            x0, _, x1, _ = (int(v) for v in title['bbox'])
            self._word = [x0, x1, float(title.get('x_wconf', ['0'])[0]), '']
            self._depth = 0
        elif self._word is not None:
            self._depth += 1  # <strong>/<em> inside a word

    def handle_endtag(self, tag):
        if self._word is None:
            return
        if self._depth:
            self._depth -= 1
            return
        text = ' '.join(self._word[3].split())
        if text:
            self._line[2].append((self._word[0], self._word[1], self._word[2], text))
        self._word = None

    def handle_data(self, data):
        if self._word is not None:
            self._word[3] += data

    def _close_line(self):
        if self._line and self._line[2]:
            words = sorted(self._line[2])
            self.lines.append(OcrLine(tuple((w[0], w[1], w[3], w[2]) for w in words), self._line[0], self._line[1],
                                      statistics.fmean(w[2] for w in words)))
        self._line = None

    def close(self):
        super().close()
        self._close_line()


def parse_hocr(hocr: str) -> tuple[OcrLine, ...]:
    """Tesseract hOCR to lines, in Tesseract's reading order."""
    if 'ocr_page' not in hocr:
        raise ParseReviewRequired('ocr_failed')
    parser = _Hocr()
    try:
        parser.feed(hocr)
        parser.close()
    except (KeyError, ValueError, IndexError) as exc:
        raise ParseReviewRequired('ocr_failed') from exc
    return tuple(parser.lines)


def to_page(page: OcrPage):
    """An OcrPage as a pdf_layout.Page in points (y upwards), so the PDF layout rules apply unchanged.

    Font size is Tesseract's per-line estimate, which jitters by up to about 30% for the same
    type. Lines within 35% of the page's median are given the median (body text), so only
    clearly larger lines (titles, headings) stand out. The baseline is the line's y, so cells of
    one table row, which Tesseract may read as separate lines, line up. A line is split into
    separate runs at gaps wider than two body sizes: table cells and tab stops on a scan.
    """
    from ruleledger.ingestion.pdf_layout import Page, Run
    scale = 72.0 / page.dpi
    body = statistics.median(ln.x_size for ln in page.lines) if page.lines else 1.0
    sizes = _heading_sizes([ln.x_size for ln in page.lines if ln.x_size > 1.35 * body])
    runs = []
    for ln in page.lines:
        size = round(sizes.get(ln.x_size, body) * scale, 1) or 1.0
        y = (page.height - ln.baseline) * scale
        group: list = []
        for word in ln.words:
            if group and word[0] - group[-1][1] > 2 * body:
                runs.append(Run(group[0][0] * scale, group[-1][1] * scale, y, size, False, ' '.join(w[2] for w in group)))
                group = []
            group.append(word)
        if group:
            runs.append(Run(group[0][0] * scale, group[-1][1] * scale, y, size, False, ' '.join(w[2] for w in group)))
    return Page(page.width * scale, page.height * scale, tuple(runs))


def _heading_sizes(sizes: list[float]) -> dict[float, float]:
    """Larger-than-body sizes clustered (within 20% of the cluster's smallest) to the cluster mean.

    Two headings of the same level come back from OCR as, say, 40 and 46; without this they
    would become different levels and the second would nest under the first.
    """
    out: dict[float, float] = {}
    cluster: list[float] = []
    for size in sorted(set(sizes)) + [float('inf')]:
        if cluster and size > 1.2 * cluster[0]:
            mean = statistics.fmean(cluster)
            out.update(dict.fromkeys(cluster, mean))
            cluster = []
        cluster.append(size)
    return out


def _normalise(image):
    """Greyscale, upright, bounded image, as PNG bytes plus its resolution and whether it has ink."""
    from PIL import Image, ImageOps
    if image.width * image.height > MAX_PIXELS:
        raise ParseReviewRequired('image_too_large')
    if min(image.width, image.height) < MIN_SIDE:
        raise ParseReviewRequired('image_too_small')
    image = ImageOps.exif_transpose(image).convert('L')
    dpi = image.info.get('dpi', (DEFAULT_DPI,))[0] or DEFAULT_DPI
    dark = sum(image.histogram()[:128])
    out = io.BytesIO()
    image.save(out, format='PNG')
    return out.getvalue(), float(dpi) if 50 <= float(dpi) <= 1200 else DEFAULT_DPI, dark > INK_SHARE * image.width * image.height, image.size


class TesseractOcr:
    """Local OCR engine. `languages` are Tesseract codes (installed traineddata), e.g. 'eng+hin'."""

    def __init__(self, *, languages: str = 'eng', timeout: float = 120.0, tesseract: str | None = None,
                 pdftoppm: str | None = None):
        if not re.fullmatch(r'[A-Za-z_]{3,20}(\+[A-Za-z_]{3,20}){0,5}', languages or ''):
            raise ValueError('Invalid OCR languages')
        self.languages = languages
        self.timeout = timeout
        self.tesseract = tesseract or shutil.which('tesseract')
        self.pdftoppm = pdftoppm or shutil.which('pdftoppm')
        if not self.tesseract:
            raise ValueError('Tesseract is not installed')

    def _run(self, args, stdin: bytes) -> bytes:
        try:
            done = subprocess.run(args, input=stdin, capture_output=True, timeout=self.timeout, check=False,
                                  env={'PATH': os.environ.get('PATH', ''), 'OMP_THREAD_LIMIT': '1'})
        except subprocess.TimeoutExpired as exc:
            raise ParseReviewRequired('ocr_timeout') from exc
        if done.returncode != 0:
            raise ParseReviewRequired('ocr_failed')
        return done.stdout

    def read_png(self, png: bytes, dpi: float, inked: bool, size: tuple[int, int]) -> OcrPage:
        hocr = self._run([self.tesseract, 'stdin', 'stdout', '-l', self.languages, '--dpi', str(round(dpi)), 'hocr'], png)
        return OcrPage(size[0], size[1], dpi, parse_hocr(hocr.decode('utf-8', 'replace')), inked)

    def read_image(self, payload: bytes) -> OcrPage:
        from PIL import Image, UnidentifiedImageError
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        try:
            with Image.open(io.BytesIO(payload)) as image:
                if getattr(image, 'n_frames', 1) > 1:
                    raise ParseReviewRequired('image_multiple_frames')
                image.load()
                png, dpi, inked, size = _normalise(image)
        except ParseReviewRequired:
            raise
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ParseReviewRequired('invalid_image') from exc
        return self.read_png(png, dpi, inked, size)

    def read_pdf_page(self, payload: bytes, page_no: int) -> OcrPage:
        """Rasterise one PDF page (1-based) at RENDER_DPI and read it."""
        if not self.pdftoppm:
            raise ParseReviewRequired('pdf_page_requires_ocr')
        from PIL import Image
        with tempfile.TemporaryDirectory() as work:
            source = os.path.join(work, 'in.pdf')
            with open(source, 'wb') as handle:
                handle.write(payload)
            rendered = self._run([self.pdftoppm, '-r', str(RENDER_DPI), '-f', str(page_no), '-l', str(page_no),
                                  '-gray', '-png', '-singlefile', source], b'')
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        try:
            with Image.open(io.BytesIO(rendered)) as image:
                image.load()
                image.info['dpi'] = (RENDER_DPI, RENDER_DPI)
                png, _, inked, size = _normalise(image)
        except ParseReviewRequired:
            raise
        except Exception as exc:
            raise ParseReviewRequired('ocr_failed') from exc
        return self.read_png(png, RENDER_DPI, inked, size)


def word_confidences(page: OcrPage) -> dict[str, int]:
    """Lowest confidence per recognised word with two or more letters or digits.

    Page confidence hides the dangerous case: a blurred "1,00,000" read as "4,00,000" at 22%
    on an otherwise clean page. Each block is rated by its weakest word (see documents._Collector).
    """
    out: dict[str, int] = {}
    for line in page.lines:
        for _, _, text, conf in line.words:
            if sum(c.isalnum() for c in text) >= 2:
                out[text] = min(out.get(text, 100), max(0, min(100, round(conf))))
    return out


def checked(page: OcrPage) -> int | None:
    """The page's confidence, or None for a blank page; refuses pages with ink that could not be read well."""
    confidence = page.confidence
    if confidence is None:
        if page.inked:
            raise ParseReviewRequired('ocr_unreadable')
        return None
    if confidence < MIN_CONFIDENCE:
        raise ParseReviewRequired('ocr_unreadable')
    return confidence


def ocr_from_env():
    """The worker's OCR engine: on when Tesseract is installed, unless RULELEDGER_OCR=off.

    RULELEDGER_OCR_LANGUAGES picks the traineddata (default 'eng+hin' where Hindi is installed).
    Without an engine, scanned pages and images go to human review as before.
    """
    if os.environ.get('RULELEDGER_OCR', '').lower() == 'off' or not shutil.which('tesseract'):
        return None
    languages = os.environ.get('RULELEDGER_OCR_LANGUAGES')
    if not languages:
        try:
            installed = subprocess.run([shutil.which('tesseract'), '--list-langs'], capture_output=True, timeout=30,
                                       check=False).stdout.decode().split()
        except subprocess.TimeoutExpired:
            installed = []
        languages = 'eng+hin' if 'hin' in installed else 'eng'
    return TesseractOcr(languages=languages)
