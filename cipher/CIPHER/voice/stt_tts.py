"""OpenAI speech-to-text (STT) and text-to-speech (TTS) providers with disclosure checks."""

from __future__ import annotations

import io
from typing import Any, Callable, Optional

from security.credentials import CredentialStore
from security.logging_filter import redact_secrets

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore[assignment,misc]

SUPPORTED_TTS_VOICES = (
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "sage",
    "shimmer",
    "verse",
)


class OpenAISpeechClient:
    """Wraps OpenAI audio transcription and speech synthesis with explicit privacy disclosure."""

    def __init__(
        self,
        credentials: CredentialStore,
        stt_model: str = "gpt-4o-mini-transcribe",
        tts_model: str = "gpt-4o-mini-tts",
        client_factory: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._credentials = credentials
        self._stt_model = stt_model
        self._tts_model = tts_model
        self._client_factory = client_factory

    def _build_client(self) -> Any:
        api_key = self._credentials.get_openai_api_key()
        if not api_key:
            raise RuntimeError("OpenAI API key is not configured for voice STT/TTS.")
        if self._client_factory is not None:
            return self._client_factory(api_key)
        if OpenAI is None:
            raise RuntimeError("The 'openai' package is not installed.")
        return OpenAI(api_key=api_key, timeout=45.0)

    def transcribe_wav(self, wav_bytes: bytes, disclosed: bool) -> str:
        if not disclosed:
            raise PermissionError(
                "OpenAI audio disclosure has not been accepted. "
                "Confirm in Settings -> Memory & Voice that microphone audio may be sent to OpenAI."
            )
        if not wav_bytes:
            return ""
        client = self._build_client()
        audio_file = io.BytesIO(wav_bytes)
        audio_file.name = "cipher_ptt.wav"
        try:
            res = client.audio.transcriptions.create(model=self._stt_model, file=audio_file)
            return str(getattr(res, "text", "") or "").strip()
        except Exception as exc:
            # Fallback to whisper-1 if gpt-4o-mini-transcribe is unavailable on the account
            if "model" in str(exc).lower() and self._stt_model != "whisper-1":
                audio_file.seek(0)
                res = client.audio.transcriptions.create(model="whisper-1", file=audio_file)
                return str(getattr(res, "text", "") or "").strip()
            raise RuntimeError(f"Speech-to-text failed: {redact_secrets(str(exc))}") from exc

    def synthesize_wav(self, text: str, voice: str = "alloy", disclosed: bool = False) -> bytes:
        if not disclosed:
            raise PermissionError(
                "OpenAI audio disclosure has not been accepted for text-to-speech."
            )
        cleaned = (text or "").strip()
        if not cleaned:
            return b""
        chosen_voice = voice if voice in SUPPORTED_TTS_VOICES else "alloy"
        client = self._build_client()
        try:
            resp = client.audio.speech.create(
                model=self._tts_model,
                voice=chosen_voice,
                input=cleaned[:4000],
                response_format="wav",
            )
            return _extract_audio_bytes(resp)
        except Exception as exc:
            if "model" in str(exc).lower() and self._tts_model != "tts-1":
                resp = client.audio.speech.create(
                    model="tts-1",
                    voice=chosen_voice,
                    input=cleaned[:4000],
                    response_format="wav",
                )
                return _extract_audio_bytes(resp)
            raise RuntimeError(f"Text-to-speech failed: {redact_secrets(str(exc))}") from exc


def _extract_audio_bytes(resp: Any) -> bytes:
    if isinstance(resp, (bytes, bytearray)):
        return bytes(resp)
    read_fn = getattr(resp, "read", None)
    if callable(read_fn):
        return bytes(read_fn())
    content = getattr(resp, "content", None)
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    raise RuntimeError("Unexpected audio response object from OpenAI SDK.")
