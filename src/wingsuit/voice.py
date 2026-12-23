"""Listens and speaks. Speech is turned into text on this PC; no sound leaves it."""

from __future__ import annotations

import contextlib
import json
import queue
import threading
from collections.abc import Callable
from importlib import metadata
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

import numpy as np

RATE = 16_000
SIZES = {"base": "about 150 MB", "small": "about 480 MB", "medium": "about 1.5 GB", "large-v3-turbo": "about 1.6 GB"}


class VoiceError(Exception):
    """Shown to the person as it is."""


def not_installed() -> str:
    """Names the place that Wingsuit was installed from: by its name alone, uv would fetch a stranger's from PyPI."""
    place = ""
    with contextlib.suppress(Exception):
        source = json.loads(metadata.distribution("wingsuit").read_text("direct_url.json") or "{}")
        if source["url"].startswith("file:"):
            place = url2pathname(urlsplit(source["url"]).path).replace("\\", "/") + "[voice]"
        elif "vcs_info" in source:
            place = f"wingsuit[voice] @ git+{source['url']}"
    how = f'Run `uv tool install "{place}"`' if place else "Install it with its [voice] part, as the README says"
    return f"Voice is not installed. {how}, then start Wingsuit again."


def microphones() -> list[str]:
    try:
        import sounddevice as sd
        api = sd.default.hostapi
        return [d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0 and d["hostapi"] == api]
    except Exception:  # noqa: BLE001  (no voice extra, or no sound system: there is nothing to choose)
        return []


class Ear:
    def __init__(self, on_level: Callable[[float], None]) -> None:
        self.on_level = on_level
        self._recording: tuple[Any, list[np.ndarray]] | None = None  # the stream, and what it has heard
        self._swapping = threading.Lock()  # held only to exchange the recording, never while Windows is asked anything
        self._model: Any = None
        self._size = ""
        self._loading = threading.Lock()

    def start(self, microphone: str = "", wanted: Callable[[], bool] = lambda: True) -> None:
        """*wanted* is asked once the microphone is on, which takes a while: by then the person may have stopped."""
        try:
            import sounddevice as sd
        except ImportError:
            raise VoiceError(not_installed()) from None
        blocks: list[np.ndarray] = []

        def hear(data: np.ndarray, _frames: int, _when: Any, _status: Any) -> None:
            blocks.append(data[:, 0].copy())
            self.on_level(min(1.0, float(np.sqrt(np.mean(data ** 2))) * 14))

        stream: Any = None
        try:
            stream = sd.InputStream(RATE, 800, microphone or None, 1, "float32", callback=hear)
            stream.start()
        except (sd.PortAudioError, ValueError) as exc:
            if stream is not None:
                stream.close()
            raise VoiceError(f"The microphone did not start: {exc}") from None
        with self._swapping:
            keep = wanted()
            if keep:
                self._recording = (stream, blocks)
        if not keep:
            stream.close()

    def stop(self, wanted: Callable[[], bool] = lambda: True) -> np.ndarray:
        with self._swapping:
            recording = self._recording if wanted() else None  # else it is already that of somebody else
            if recording:
                self._recording = None
        if recording is None:
            return np.zeros(0, np.float32)
        stream, blocks = recording
        stream.stop()
        stream.close()
        return np.concatenate(blocks) if blocks else np.zeros(0, np.float32)

    def drop(self) -> None:
        """Let go of the microphone and forget what it heard. Waits for nothing, so any thread may call it."""
        with self._swapping:
            recording, self._recording = self._recording, None
        if recording:
            stream, blocks = recording
            threading.Thread(target=lambda: (stream.abort(), stream.close(), blocks.clear()),
                             name="wingsuit-hush", daemon=True).start()

    def load(self, size: str, tell: Callable[[str], None] | None = None) -> None:
        """Without *tell* there is nobody to tell about a download, so it loads only what is on this PC already."""
        with self._loading:
            if not (self._model and self._size == size):
                self._load(size, tell)

    def _load(self, size: str, tell: Callable[[str], None] | None) -> None:
        try:
            from faster_whisper import WhisperModel, download_model
        except ImportError:
            raise VoiceError(not_installed()) from None
        try:
            try:
                folder = download_model(size, local_files_only=True)
            except Exception:  # noqa: BLE001  (the library raises a different error for each way it can be missing)
                if tell is None:
                    return
                tell(f"Downloading the speech model, {SIZES.get(size, 'once')}. This happens once.")
                folder = download_model(size)
            self._model = WhisperModel(folder, device="cpu", compute_type="int8", cpu_threads=8)
        except Exception as exc:  # noqa: BLE001
            raise VoiceError(f"The speech model could not be loaded: {exc}") from None
        self._size = size

    def write(self, sound: np.ndarray) -> str:
        """What was said, or "" when nobody spoke."""
        if len(sound) < RATE * 0.3:
            return ""
        if not np.any(sound):
            raise VoiceError("The microphone gave no sound. Check Settings > Privacy & security > Microphone.")
        parts, _ = self._model.transcribe(sound, beam_size=3, vad_filter=True, condition_on_previous_text=False)
        return " ".join(part.text.strip() for part in parts).strip()


class Mouth:
    """Windows' own voice."""

    def __init__(self) -> None:
        self._lines: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None

    def say(self, text: str) -> None:
        """Speaks *text* instead of what is being said now; "" only stops."""
        if self._thread is None:
            if not text:
                return
            self._thread = threading.Thread(target=self._run, name="wingsuit-voice", daemon=True)
            self._thread.start()
        self._lines.put(text)

    def _run(self) -> None:
        import comtypes
        import comtypes.client
        comtypes.CoInitializeEx(0)
        voice = comtypes.client.CreateObject("SAPI.SpVoice")
        while True:
            voice.Speak(self._lines.get(), 1 | 2 | 16)  # go on at once, drop what is being said, plain text
