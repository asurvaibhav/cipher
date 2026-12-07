"""Modular Voice Activity Detection (VAD) for CIPHER push-to-talk audio."""

from __future__ import annotations

import array
import math
from typing import Optional

try:
    import webrtcvad  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    webrtcvad = None


class VoiceActivityDetector:
    """Detects speech frames using webrtcvad when available, or pure-Python RMS energy fallback."""

    def __init__(
        self,
        sample_rate: int = 16000,
        aggressiveness: int = 2,
        rms_threshold: float = 380.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.rms_threshold = rms_threshold
        self._vad = None
        if webrtcvad is not None and sample_rate in (8000, 16000, 32000, 48000):
            try:
                self._vad = webrtcvad.Vad(max(0, min(3, aggressiveness)))
            except Exception:
                self._vad = None

    @property
    def backend_name(self) -> str:
        return "webrtcvad" if self._vad is not None else "rms_energy"

    def is_speech(self, pcm16_bytes: bytes) -> bool:
        if not pcm16_bytes:
            return False
        if self._vad is not None:
            # webrtcvad requires 10, 20, or 30ms frames
            expected_20ms = int(self.sample_rate * 0.02) * 2
            if len(pcm16_bytes) == expected_20ms:
                try:
                    return bool(self._vad.is_speech(pcm16_bytes, self.sample_rate))
                except Exception:
                    pass
        return self._rms_pcm16(pcm16_bytes) >= self.rms_threshold

    def filter_speech_chunks(self, chunks: list[bytes], padding_chunks: int = 2) -> list[bytes]:
        """Keep speech frames plus small leading/trailing context padding."""
        if not chunks:
            return []
        flags = [self.is_speech(c) for c in chunks]
        if not any(flags):
            return []
        keep = [False] * len(chunks)
        for idx, active in enumerate(flags):
            if active:
                lo = max(0, idx - padding_chunks)
                hi = min(len(chunks), idx + padding_chunks + 1)
                for j in range(lo, hi):
                    keep[j] = True
        return [c for c, k in zip(chunks, keep) if k]

    @staticmethod
    def _rms_pcm16(pcm16_bytes: bytes) -> float:
        even_len = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if even_len <= 0:
            return 0.0
        samples = array.array("h")
        samples.frombytes(pcm16_bytes[:even_len])
        if not samples:
            return 0.0
        sq_sum = sum(s * s for s in samples)
        return math.sqrt(sq_sum / len(samples))
