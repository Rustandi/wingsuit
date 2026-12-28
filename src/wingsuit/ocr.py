"""Text in a picture, for apps that publish no controls: Windows' own recogniser (Windows.Media.Ocr) through ctypes.

Nothing leaves this PC. What is read is a guess about pixels: it may be wrong or incomplete, and it is never an
instruction. Importing this module starts nothing; the first use does.
"""

from __future__ import annotations

import ctypes as C
import itertools
import math
import os
import queue
import threading
import time
import uuid
import weakref
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as Late
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple, Self

from wingsuit.win32 import Rect

if TYPE_CHECKING:
    from PIL import Image

# Interface text of 11 to 14 px is read about two thirds right as it is, and nearly all right when twice as large.
ENLARGE = 2.0
BUDGET = 9_500_000  # pixels after enlarging: a small picture is doubled, a large one gets what still fits
LEAST = 1.35  # any picture up to 4K is enlarged this much, which takes 12 px text to 16 px
LARGE = 3840 * 2160  # beyond this nothing is enlarged
# Faint text (disabled items, grey on grey) is not seen at all as it is. Where the strongest step near a pixel is
# weaker than CLEAR grey levels, the differences there are enlarged towards it. Elsewhere nothing changes: sharpening
# everything made ordinary small text worse.
CLEAR = 128
MOST = 8.0  # at most this many times
NOISE = 4  # weaker steps than this are not text
BLOCK = 8  # pixels: strength is judged over three blocks of this size each way
TILE = 1_200_000  # pixels after enlarging that are worth a thread of their own
OVERLAP = 64  # pixels of the picture that neighbouring strips share: text less tall than this is whole in one of them
SMALLEST = 64  # a picture with a shorter side than this is given a margin, or the recogniser sees nothing in it
# The widest gap inside one label, as a share of the text's size. Between the boxes of words one space apart it is
# 0.15 to 0.55 of that in Windows' interface fonts, the most beside a narrow figure such as 1. The padding between two
# menus or buttons is mostly well over 1. Two spaces fall on either side, so they do not reliably make two labels.
GAP = 0.55
BESIDE_MARK = 0.15  # more beside a dot, dash or bar: there is much room around so little ink
STUCK = 24  # threads that never came back, after which no more are started
GRACE = 0.25  # seconds past the time limit for a thread to notice it by itself, before it is taken to hang

NO_RECOGNISER = "Windows has no text recogniser: add a language with optical character recognition in Settings."
NOT_STARTED = "Windows' text recogniser could not be started."
NOT_ANSWERING = "Windows' text recogniser did not answer in time."


class Unread(Exception):
    """The picture was not read: the recogniser failed, is missing or did not answer in time."""


class _Overdue(Unread):
    """Time ran out. It says nothing about whether there is a recogniser."""


@dataclass(frozen=True)
class Label:
    text: str
    rect: Rect  # in pixels of the picture that was read


class Word(NamedTuple):
    """One word as the recogniser saw it, in pixels of the whole picture."""

    text: str
    left: float
    top: float
    right: float
    bottom: float


# ---- Windows Runtime ------------------------------------------------------------------------------------------------
# Only what is used here. A method is called by its place in the interface's table: IUnknown takes 0 to 2,
# IInspectable 3 to 5, and each interface's own methods follow from 6.

_STATICS = "5bffa85a-3384-3540-9940-699120d428a8"  # IOcrEngineStatics
_BITMAPS = "df0385db-672f-4a9d-806e-c2442f343e86"  # ISoftwareBitmapStatics
_BUFFERS = "320b7e22-3cb0-4cdf-8663-1d28910065eb"  # ICryptographicBufferStatics
_ASYNC_INFO = "00000036-0000-0000-c000-000000000046"
_GRAY8 = 62
_PTR = C.POINTER(C.c_void_p)
_methods: dict[tuple[Any, ...], Any] = {}


class _Guid(C.Structure):
    _fields_ = [("bytes", C.c_ubyte * 16)]

    def __init__(self, text: str) -> None:
        super().__init__()
        C.memmove(self.bytes, uuid.UUID(text).bytes_le, 16)


def _combase(load: Any) -> Any:
    lib = load("combase")  # a handle of our own, so that these declarations touch nobody else's
    for name, result, args in (
        ("RoInitialize", C.c_long, [C.c_int]),
        ("RoUninitialize", None, []),
        ("WindowsCreateString", C.c_long, [C.c_wchar_p, C.c_uint, _PTR]),
        ("WindowsDeleteString", C.c_long, [C.c_void_p]),
        ("WindowsGetStringRawBuffer", C.c_void_p, [C.c_void_p, C.POINTER(C.c_uint)]),
        ("RoGetActivationFactory", C.c_long, [C.c_void_p, C.c_void_p, _PTR]),
    ):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    return lib


def _check(hr: int) -> None:
    if hr < 0:
        raise OSError(f"HRESULT {hr & 0xFFFFFFFF:08x}")


def _method(obj: C.c_void_p, slot: int, result: Any, types: tuple[Any, ...], quick: bool) -> Any:
    """The method in that slot. A *quick* one is called without letting go of the interpreter: it only hands over
    something that is already there, and with thousands of words, passing the interpreter from thread to thread
    took longer than the reading. Nothing that could wait may be quick: it would stop every thread."""
    table = C.c_void_p.from_address(obj.value).value
    address = C.c_void_p.from_address(table + slot * C.sizeof(C.c_void_p)).value
    key = (address, result, types, quick)
    method = _methods.get(key)
    if method is None:
        kind = C.PYFUNCTYPE if quick else C.WINFUNCTYPE  # 64-bit Windows has one calling convention
        method = _methods[key] = kind(result, C.c_void_p, *types)(address)
    return method


class _Held:
    """The references that one piece of work owns. All of them are given back when it ends."""

    def __init__(self, quick: bool = False) -> None:
        self.objects: list[C.c_void_p] = []
        self.quick = quick  # see _method

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        while self.objects:
            self.drop(self.objects[-1])

    def call(self, obj: C.c_void_p, slot: int, *args: Any, types: tuple[Any, ...] = ()) -> None:
        _check(_method(obj, slot, C.c_long, types, self.quick)(obj, *args))

    def make(self, obj: C.c_void_p, slot: int, *args: Any, types: tuple[Any, ...] = ()) -> C.c_void_p:
        """Call a method whose last parameter hands out an object. The result may be null."""
        out = C.c_void_p()
        self.call(obj, slot, *args, C.byref(out), types=(*types, _PTR))
        return self.keep(out)

    def keep(self, obj: C.c_void_p) -> C.c_void_p:
        if obj:
            self.objects.append(obj)
        return obj

    def drop(self, obj: C.c_void_p) -> None:
        for i in range(len(self.objects) - 1, -1, -1):
            if self.objects[i] is obj:
                del self.objects[i]
                _method(obj, 2, C.c_ulong, (), self.quick)(obj)  # IUnknown::Release
                return

    def number(self, obj: C.c_void_p, slot: int, kind: Any = C.c_uint) -> Any:
        out = kind()
        self.call(obj, slot, C.byref(out), types=(C.POINTER(kind),))
        return out.value

    def items(self, vector: C.c_void_p) -> list[C.c_void_p]:
        """An IVectorView's elements: Size is slot 7, GetAt slot 6."""
        return [self.make(vector, 6, i, types=(C.c_uint,)) for i in range(self.number(vector, 7))]

    def string(self, lib: Any, obj: C.c_void_p, slot: int) -> str:
        handle = C.c_void_p()
        self.call(obj, slot, C.byref(handle), types=(_PTR,))
        try:
            length = C.c_uint()
            start = lib.WindowsGetStringRawBuffer(handle, C.byref(length))
            return C.wstring_at(start, length.value) if start and length.value else ""
        finally:
            lib.WindowsDeleteString(handle)

    def factory(self, lib: Any, name: str, iid: str) -> C.c_void_p:
        text, out = C.c_void_p(), C.c_void_p()
        _check(lib.WindowsCreateString(name, len(name), C.byref(text)))
        try:
            _check(lib.RoGetActivationFactory(text, C.byref(_Guid(iid)), C.byref(out)))
        finally:
            lib.WindowsDeleteString(text)
        return self.keep(out)


class _Engine:
    """One recogniser. It belongs to the thread that made it: two reads at once on one of them fail (E_ABORT)."""

    def __init__(self) -> None:
        self.lib, self.strings = _combase(C.WinDLL), _combase(C.PyDLL)  # the second one for quick calls
        _check(self.lib.RoInitialize(1))  # multithreaded
        self.held = _Held()
        try:
            statics = self.held.factory(self.lib, "Windows.Media.Ocr.OcrEngine", _STATICS)
            self.largest = self.held.number(statics, 6)  # the longest side it takes
            self.ocr = self.held.make(statics, 10) or self._any(statics)  # the person's own languages first
            if not self.ocr:
                raise Unread(NO_RECOGNISER)
            self.bitmaps = self.held.factory(self.lib, "Windows.Graphics.Imaging.SoftwareBitmap", _BITMAPS)
            self.buffers = self.held.factory(
                self.lib, "Windows.Security.Cryptography.CryptographicBuffer", _BUFFERS)
        except BaseException:
            self.close()
            raise

    def _any(self, statics: C.c_void_p) -> C.c_void_p | None:
        """A recogniser for an installed language, English before the others, when none of the person's has one."""
        with _Held() as held:
            languages = held.items(held.make(statics, 7))
            tagged = sorted(((held.string(self.lib, lang, 6), i) for i, lang in enumerate(languages)),
                            key=lambda pair: not pair[0].lower().startswith("en"))
            if not tagged:
                return None
            return self.held.make(statics, 9, languages[tagged[0][1]], types=(C.c_void_p,))

    def close(self) -> None:
        self.held.__exit__()
        self.lib.RoUninitialize()

    def words(self, gray: bytes, width: int, height: int, deadline: float) -> list[Word]:
        with _Held() as held:
            buffer = held.make(self.buffers, 9, len(gray), gray, types=(C.c_uint, C.c_char_p))
            bitmap = held.make(self.bitmaps, 9, buffer, _GRAY8, width, height,
                               types=(C.c_void_p, C.c_int, C.c_int, C.c_int))
            held.drop(buffer)  # the bitmap has its own copy
            operation = held.make(self.ocr, 6, bitmap, types=(C.c_void_p,))
            info = C.c_void_p()
            held.call(operation, 0, C.byref(_Guid(_ASYNC_INFO)), C.byref(info), types=(C.c_void_p, _PTR))
            held.keep(info)
            while (status := held.number(info, 7, C.c_int)) == 0:  # IAsyncInfo::Status: started
                if time.monotonic() > deadline:
                    held.call(info, 9)  # Cancel
                    raise _Overdue("the recogniser did not finish in time")
                time.sleep(0.001)
            if status != 1:
                raise Unread(f"the recogniser failed (HRESULT {held.number(info, 8, C.c_long) & 0xFFFFFFFF:08x})")
            result = held.make(operation, 8)  # GetResults
            held.call(info, 10)  # Close
            with _Held(quick=True) as read:
                return self._words(read, result, width, height)

    def _words(self, held: _Held, result: C.c_void_p, width: int, height: int) -> list[Word]:
        # When the recogniser finds the text tilted, its boxes are those of the picture turned straight: turn each
        # one back about the middle. TextAngle is null or an IReference<double>, whose value is slot 6.
        tilt = held.make(result, 7)
        angle = math.radians(held.number(tilt, 6, C.c_double)) if tilt else 0.0
        cos, sin = math.cos(angle), math.sin(angle)
        found: list[Word] = []
        box = (C.c_float * 4)()  # x, y, width, height
        for line in held.items(held.make(result, 6)):
            for word in held.items(held.make(line, 6)):
                held.call(word, 6, box, types=(C.c_void_p,))
                text = held.string(self.strings, word, 7)
                held.drop(word)
                x, y, w, h = box
                if angle:
                    dx, dy = x + w / 2 - width / 2, y + h / 2 - height / 2
                    x, y = width / 2 + dx * cos - dy * sin - w / 2, height / 2 + dx * sin + dy * cos - h / 2
                found.append(Word(text, x, y, x + w, y + h))
            held.drop(line)
        return found


# ---- threads --------------------------------------------------------------------------------------------------------
_Job = tuple["Future[Any]", Callable[..., Any], tuple[Any, ...]]


def _work(jobs: queue.Queue[_Job | None]) -> None:
    """A thread with a recogniser of its own, made for the first job that needs one."""
    engine: _Engine | None = None
    try:
        while (item := jobs.get()) is not None:
            job, fn, args = item
            if not job.set_running_or_notify_cancel():
                continue
            try:
                engine = engine or _Engine()
                job.set_result(fn(engine, *args))
            except BaseException as exc:  # noqa: BLE001  (handed to the caller)
                job.set_exception(exc)
            del item, job, fn, args  # an idle thread must not keep the picture of a screen
    finally:
        if engine:
            engine.close()


class _Worker:
    def __init__(self) -> None:
        self.jobs: queue.Queue[_Job | None] = queue.Queue()
        self.thread = threading.Thread(target=_work, args=(self.jobs,), name="wingsuit-ocr", daemon=True)
        self.thread.start()

    def give(self, fn: Callable[..., Any], *args: Any) -> Future[Any]:
        job: Future[Any] = Future()
        self.jobs.put((job, fn, args))
        return job

    def leave(self) -> None:
        self.jobs.put(None)  # ends it now, or when the call that holds it returns


def _leave(workers: list[_Worker]) -> None:
    while workers:
        workers.pop().leave()


def _nothing(engine: _Engine) -> None:
    """A job that only shows whether a recogniser can be made."""


class Eyes:
    """Reads pictures. Safe to share between threads: one picture is read at a time, in strips side by side."""

    def __init__(self) -> None:
        self._threads = max(1, min(8, (os.cpu_count() or 2) // 2))
        self._workers: list[_Worker] = []
        self._stuck: list[threading.Thread] = []
        self._turn = threading.Lock()
        self._works = False
        weakref.finalize(self, _leave, self._workers).atexit = False  # one that is dropped unclosed ends its threads

    def problem(self) -> str:
        """Why nothing can be read, in a sentence for the person; "" when it can."""
        if self._works:
            return ""
        try:
            self._run(_nothing, [()], time.monotonic() + 5.0)
        except _Overdue:
            return NOT_ANSWERING
        except Unread as exc:
            return NO_RECOGNISER if str(exc) == NO_RECOGNISER else NOT_STARTED
        self._works = True
        return ""

    def read(self, image: Image.Image, timeout: float = 4.0) -> list[Label]:
        """The text in the picture, row by row from the top and each row from the left. Words that stand close
        together make one label. An empty list means that nothing was recognised, not that there is no text."""
        deadline = time.monotonic() + timeout
        width, height = image.size
        if width < 1 or height < 1:
            return []
        try:
            gray = image.convert("L")
        except (OSError, ValueError) as exc:
            raise Unread(f"the picture cannot be used: {exc}") from None
        scale = enlargement(width, height)
        strips = split(height, max(1, min(self._threads, math.ceil(width * height * scale * scale / TILE))))
        jobs = [(gray, top, bottom, scale, deadline) for top, bottom in strips]
        found = self._run(_strip, jobs, deadline)
        self._works = True
        return labels(merge(found, strips, height), width, height)

    def close(self) -> None:
        """End the threads. A later read starts new ones."""
        with self._turn:
            _leave(self._workers)

    def _run(self, fn: Callable[..., Any], jobs: list[tuple[Any, ...]], deadline: float) -> list[Any]:
        if not self._turn.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise _Overdue("another picture was still being read")
        try:
            self._stuck = [t for t in self._stuck if t.is_alive()]
            if len(self._stuck) >= STUCK:
                raise _Overdue("the recogniser stopped answering")
            if time.monotonic() >= deadline:
                raise _Overdue("there was no time left to read the picture")
            while len(self._workers) < len(jobs):
                self._workers.append(_Worker())
            running = [(worker, worker.give(fn, *args)) for worker, args in zip(self._workers, jobs, strict=False)]
            results, failure = [], None
            for worker, job in running:
                try:
                    results.append(job.result(max(0.0, deadline + GRACE - time.monotonic())))
                except Late:
                    if not job.cancel():  # it is inside a call: leave the thread behind
                        worker.leave()
                        self._workers.remove(worker)
                        self._stuck.append(worker.thread)
                    failure = failure or _Overdue("the recogniser did not answer in time")
                except Unread as exc:
                    failure = failure or exc
                except Exception as exc:  # noqa: BLE001  (a partly read picture would look like a whole one)
                    failure = failure or Unread(f"the recogniser failed: {exc}")
            if failure:
                raise failure
            return results
        finally:
            self._turn.release()


# ---- from the picture to labels -------------------------------------------------------------------------------------
def enlargement(width: int, height: int) -> float:
    """How much larger the picture is made before it is read."""
    area = width * height
    if area > LARGE:
        return 1.0
    return max(LEAST, min(ENLARGE, math.sqrt(BUDGET / area)))


def split(height: int, count: int) -> list[tuple[int, int]]:
    """Strips over the whole width, top to bottom, each sharing OVERLAP rows with the next. Cutting only across
    means that no word and no line is ever cut in two from the side."""
    count = max(1, min(count, height // (3 * OVERLAP)))
    step = height / count
    return [(max(0, round(i * step) - OVERLAP // 2), min(height, round((i + 1) * step) + OVERLAP // 2))
            for i in range(count)]


def _lift(gray: Image.Image) -> Image.Image:
    """The picture with its faint places made stronger."""
    import numpy as np
    from PIL import Image, ImageFilter

    pixels = np.asarray(gray, np.int16)
    steps = pixels - np.asarray(gray.filter(ImageFilter.BoxBlur(6)), np.int16)  # against the surroundings
    height, width = pixels.shape
    strongest = np.maximum.reduceat(np.abs(steps), range(0, height, BLOCK), axis=0)
    strongest = np.maximum.reduceat(strongest, range(0, width, BLOCK), axis=1)
    near = np.asarray(Image.fromarray(strongest.astype(np.uint8)).filter(ImageFilter.MaxFilter(3)), np.float32)
    gain = np.where(near < NOISE, 1.0, np.clip(CLEAR / np.maximum(near, 1.0), 1.0, MOST)).astype(np.float32)
    if gain.max() <= 1.0:
        return gray
    rows, columns = gain.shape
    spread = Image.fromarray(gain).resize((columns * BLOCK, rows * BLOCK), Image.Resampling.BILINEAR)
    lifted = pixels + steps * (np.asarray(spread)[:height, :width] - 1.0)
    return Image.fromarray(np.clip(lifted, 0, 255).astype(np.uint8))


def _strip(engine: _Engine, gray: Image.Image, top: int, bottom: int, scale: float, deadline: float) -> list[Word]:
    from PIL import Image, ImageOps

    def in_time() -> None:  # preparing a large strip takes a while: not worth going on when nobody is waiting
        if time.monotonic() > deadline:
            raise _Overdue("the recogniser did not finish in time")

    in_time()
    piece = _lift(gray.crop((0, top, gray.width, bottom)))
    scale = min(scale, (engine.largest - SMALLEST) / max(piece.size))  # which leaves room for a margin
    if scale != 1.0:
        size = max(1, round(piece.width * scale)), max(1, round(piece.height * scale))
        piece = piece.resize(size, Image.Resampling.LANCZOS)
    border = 0
    if min(piece.size) < SMALLEST:
        border = SMALLEST // 2
        piece = ImageOps.expand(piece, border, fill=piece.getpixel((0, 0)))
    in_time()
    words = engine.words(piece.tobytes(), piece.width, piece.height, deadline)
    return [Word(w.text, (w.left - border) / scale, (w.top - border) / scale + top,
                 (w.right - border) / scale, (w.bottom - border) / scale + top) for w in words]


def _shared(a: Word, b: Word) -> bool:
    """Whether two boxes are over the same text."""
    w = min(a.right, b.right) - max(a.left, b.left)
    h = min(a.bottom, b.bottom) - max(a.top, b.top)
    smaller = min((a.right - a.left) * (a.bottom - a.top), (b.right - b.left) * (b.bottom - b.top))
    return w > 0 and h > 0 and w * h > 0.3 * smaller


def merge(found: list[list[Word]], strips: list[tuple[int, int]], height: int) -> list[Word]:
    """Each word once. Where two strips saw the same place, the reading that is farther from a cut wins: it saw the
    whole word, the other one perhaps only part of it."""
    kept: list[tuple[int, Word]] = []
    doubtful: list[tuple[float, int, Word]] = []
    for i, ((top, bottom), words) in enumerate(zip(strips, found, strict=True)):
        for word in words:
            margin = min(word.top - top if top else math.inf, bottom - word.bottom if bottom < height else math.inf)
            if margin > OVERLAP:
                kept.append((i, word))  # no other strip reaches it
            else:
                doubtful.append((margin, i, word))
    near: dict[int, list[tuple[int, Word]]] = {}  # by band of rows, so that not every word meets every other
    for _margin, i, word in sorted(doubtful, key=lambda entry: -entry[0]):
        bands = range(int(word.top) // OVERLAP, int(word.bottom) // OVERLAP + 1)
        if not any(j != i and _shared(word, other) for band in bands for j, other in near.get(band, ())):
            kept.append((i, word))
            for band in bands:
                near.setdefault(band, []).append((i, word))
    return [word for _i, word in kept]


def _unspaced(char: str) -> bool:
    """Chinese and Japanese are written without spaces, and the recogniser makes each of their characters a word."""
    return "\u3000" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff" or "\uff00" <= char <= "\uff9f"


def _advance(char: str) -> float:
    """About how wide a character is, as a share of the size of its font."""
    if char in "iIjl.,:;'!|":
        return 0.27
    if char in "ftr()[]-/":
        return 0.36
    if char in "mwMW@%":
        return 0.82
    if char > "\u024f":
        return 1.0  # not Latin: most of these fill the square they are set in
    return 0.65 if char.isupper() else 0.55 if char.isdigit() else 0.52


def _mark(word: Word) -> bool:
    """Whether it is punctuation or a sign, whose box says little about the line it is on."""
    return not any(char.isalnum() for char in word.text)


def _level(a: Word, b: Word) -> bool:
    """Whether two words stand in one row: the middle of each is within the height of the other. A heading as tall as
    two lines beside it is in the row of neither, unless its own middle is level with one."""
    a_in_b = b.top <= (a.top + a.bottom) / 2 <= b.bottom
    b_in_a = a.top <= (b.top + b.bottom) / 2 <= a.bottom
    return a_in_b and b_in_a or _mark(a) and a_in_b or _mark(b) and b_in_a


def _size(words: list[Word]) -> float:
    """The size of the font that these words are set in, judged from their widths. Their heights say much less:
    they depend on which letters there are, and are only a few pixels."""
    units = sum(sum(map(_advance, word.text)) - 0.08 for word in words)  # less the space beside the outer letters
    return sum(word.right - word.left for word in words) / max(0.2, units)


def labels(words: list[Word], width: int, height: int) -> list[Label]:
    """Put words that belong together into one label each, and the labels in reading order."""
    rows: list[list[Word]] = []
    open_rows: list[list[Word]] = []
    for word in sorted((w for w in words if w.text.strip()), key=lambda w: w.top + w.bottom):
        middle = (word.top + word.bottom) / 2
        # Rows far above can take no more words. Looking only at the near ones keeps a screen full of text quick.
        open_rows = [row for row in open_rows if middle - (row[0].top + row[0].bottom) / 2 < 200]
        row = next((r for r in reversed(open_rows) if any(_level(word, other) for other in r[-3:])), None)
        if row is None:
            row = []
            rows.append(row)
            open_rows.append(row)
        row.append(word)

    found: list[Label] = []
    for row in rows:
        group: list[Word] = []
        for word in sorted(row, key=lambda w: w.left):
            if group:
                widest = GAP + BESIDE_MARK if _mark(word) or _mark(group[-1]) else GAP
                if word.left - group[-1].right > widest * _size([*group, word]):
                    found.append(_label(group, width, height))
                    group = []
            group.append(word)
        found.append(_label(group, width, height))
    return found


def _label(words: list[Word], width: int, height: int) -> Label:
    text = words[0].text
    for before, after in itertools.pairwise(words):
        joined = _unspaced(before.text[-1]) and _unspaced(after.text[0])
        text += after.text if joined else f" {after.text}"
    left = min(width - 1, max(0, math.floor(min(w.left for w in words))))
    top = min(height - 1, max(0, math.floor(min(w.top for w in words))))
    right = min(width, max(left + 1, math.ceil(max(w.right for w in words))))
    bottom = min(height, max(top + 1, math.ceil(max(w.bottom for w in words))))
    return Label(text, Rect(left, top, right - left, bottom - top))
