"""Optional microphone input and interruptible audio playback (never required to start CIPHER)."""

from __future__ import annotations

import io
import logging
import threading
import time
from typing import Callable, Optional
import wave

from voice.vad import VoiceActivityDetector

logger = logging.getLogger("cipher.audio")

try:
    import numpy as np
    import sounddevice as sd
except Exception:  # pragma: no cover - audio libraries/hardware optional
    np = None  # type: ignore[assignment]
    sd = None  # type: ignore[assignment]


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def wav_bytes_to_pcm_meta(wav_bytes: bytes) -> tuple[bytes, int, int]:
    buf = io.BytesIO(wav_bytes)
    with wave.open(buf, "rb") as wf:
        return wf.readframes(wf.getnframes()), wf.getframerate(), wf.getnchannels()


class AudioIO:
    """Explicit push-to-talk recorder & interruptible playback engine (zero background recording)."""

    def __init__(
        self,
        sample_rate: int = 16000,
        vad: Optional[VoiceActivityDetector] = None,
        max_record_seconds: float = 45.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.vad = vad or VoiceActivityDetector(sample_rate=sample_rate)
        self.max_record_seconds = max_record_seconds

        self._lock = threading.Lock()
        self._recording = False
        self._chunks: list[bytes] = []
        self._input_stream = None
        self._record_started_at = 0.0

        self._playback_stop_event = threading.Event()
        self._playing = False

    @property
    def is_available(self) -> bool:
        if sd is None or np is None:
            return False
        try:
            devices = sd.query_devices()
            return bool(devices)
        except Exception:
            return False

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    @property
    def is_playing(self) -> bool:
        return self._playing

    def start_push_to_talk(self, on_auto_stop: Optional[Callable[[], None]] = None) -> bool:
        """Start capturing microphone frames ONLY when user explicitly presses Push-to-Talk."""
        if sd is None or np is None:
            raise RuntimeError("Audio libraries ('sounddevice', 'numpy') are unavailable; use text chat.")

        with self._lock:
            if self._recording:
                return True
            self._chunks = []
            self._recording = True
            self._record_started_at = time.monotonic()

            blocksize = int(self.sample_rate * 0.02)  # 20ms frames for clean VAD

            def _callback(indata, _frames, _time_info, status) -> None:
                if status:
                    logger.debug("Audio input status: %s", status)
                with self._lock:
                    if not self._recording:
                        return
                    self._chunks.append(bytes(indata))
                    if (time.monotonic() - self._record_started_at) >= self.max_record_seconds:
                        self._recording = False
                        if on_auto_stop is not None:
                            threading.Thread(target=on_auto_stop, daemon=True).start()

            try:
                self._input_stream = sd.RawInputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=blocksize,
                    callback=_callback,
                )
                self._input_stream.start()
                return True
            except Exception as exc:
                self._recording = False
                self._input_stream = None
                raise RuntimeError(f"Microphone unavailable: {exc}") from exc

    def stop_push_to_talk(self) -> Optional[bytes]:
        """Stop capturing immediately and return trimmed WAV bytes if speech was detected."""
        stream = None
        with self._lock:
            self._recording = False
            stream = self._input_stream
            self._input_stream = None
            captured = list(self._chunks)
            self._chunks = []

        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

        speech_chunks = self.vad.filter_speech_chunks(captured)
        if not speech_chunks:
            return None
        return pcm16_to_wav_bytes(b"".join(speech_chunks), sample_rate=self.sample_rate, channels=1)

    def play_wav_interruptible(self, wav_bytes: bytes) -> bool:
        """Play WAV audio synchronously in chunks so stop_playback() interrupts rapidly."""
        if sd is None or np is None:
            return False

        self.stop_playback()
        self._playback_stop_event.clear()
        self._playing = True
        try:
            pcm, sr, channels = wav_bytes_to_pcm_meta(wav_bytes)
            arr = np.frombuffer(pcm, dtype=np.int16)
            if channels > 1:
                arr = arr.reshape(-1, channels)

            chunk_frames = max(1024, int(sr * 0.08))
            with sd.OutputStream(samplerate=sr, channels=channels, dtype="int16") as out:
                idx = 0
                total = len(arr)
                while idx < total and not self._playback_stop_event.is_set():
                    end = min(total, idx + chunk_frames)
                    out.write(arr[idx:end])
                    idx = end
            return not self._playback_stop_event.is_set()
        except Exception as exc:
            logger.warning("Audio playback failed: %s", exc)
            return False
        finally:
            self._playing = False

    def stop_playback(self) -> None:
        self._playback_stop_event.set()
