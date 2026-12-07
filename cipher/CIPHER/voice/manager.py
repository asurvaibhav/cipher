"""Push-to-talk voice controller coordinating AudioIO, OpenAI STT/TTS, and UI state."""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from config import VoiceConfig
from core.state import CompanionState
from voice.audio_io import AudioIO
from voice.stt_tts import OpenAISpeechClient

logger = logging.getLogger("cipher.voice")


class VoiceController:
    """Manages explicit push-to-talk input and interruptible spoken replies."""

    def __init__(
        self,
        voice_config: VoiceConfig,
        speech_client: OpenAISpeechClient,
        audio_io: Optional[AudioIO] = None,
        on_state: Optional[Callable[[CompanionState], None]] = None,
        on_transcript: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._config = voice_config
        self._speech = speech_client
        self._audio = audio_io or AudioIO()
        self._on_state = on_state
        self._on_transcript = on_transcript
        self._on_error = on_error
        self._tts_thread: Optional[threading.Thread] = None

    def update_config(self, voice_config: VoiceConfig) -> None:
        self._config = voice_config

    @property
    def audio_available(self) -> bool:
        return self._audio.is_available

    @property
    def is_listening(self) -> bool:
        return self._audio.is_recording

    def begin_push_to_talk(self) -> bool:
        if not self._config.enabled:
            if self._on_error:
                self._on_error("Voice mode is disabled. Enable it in Settings -> Memory & Voice.")
            return False
        if not self._config.openai_audio_disclosed:
            if self._on_error:
                self._on_error(
                    "OpenAI audio disclosure required before recording: microphone audio is sent to OpenAI for transcription."
                )
            return False

        self.interrupt_speech()
        try:
            started = self._audio.start_push_to_talk(on_auto_stop=self.end_push_to_talk)
            if started and self._on_state:
                self._on_state(CompanionState.LISTENING)
            return started
        except Exception as exc:
            if self._on_error:
                self._on_error(str(exc))
            return False

    def end_push_to_talk(self) -> None:
        wav_bytes = self._audio.stop_push_to_talk()
        if self._on_state:
            self._on_state(CompanionState.IDLE)
        if not wav_bytes:
            return

        def _transcribe_worker() -> None:
            try:
                if self._on_state:
                    self._on_state(CompanionState.THINKING)
                text = self._speech.transcribe_wav(
                    wav_bytes,
                    disclosed=self._config.openai_audio_disclosed,
                )
                if text and self._on_transcript:
                    self._on_transcript(text)
                elif self._on_state:
                    self._on_state(CompanionState.IDLE)
            except Exception as exc:
                logger.warning("Push-to-talk transcription error: %s", exc)
                if self._on_state:
                    self._on_state(CompanionState.ERROR)
                if self._on_error:
                    self._on_error(str(exc))

        threading.Thread(target=_transcribe_worker, name="cipher-stt", daemon=True).start()

    def speak_async(self, text: str) -> None:
        if not self._config.enabled or not self._config.openai_audio_disclosed:
            return
        if not self._audio.is_available or not (text or "").strip():
            return

        self.interrupt_speech()

        def _tts_worker() -> None:
            try:
                wav = self._speech.synthesize_wav(
                    text=text,
                    voice=self._config.tts_voice,
                    disclosed=self._config.openai_audio_disclosed,
                )
                if wav:
                    if self._on_state:
                        self._on_state(CompanionState.SPEAKING)
                    self._audio.play_wav_interruptible(wav)
            except Exception as exc:
                logger.warning("TTS playback warning: %s", exc)
            finally:
                if self._on_state:
                    self._on_state(CompanionState.IDLE)

        self._tts_thread = threading.Thread(target=_tts_worker, name="cipher-tts", daemon=True)
        self._tts_thread.start()

    def interrupt_speech(self) -> None:
        self._audio.stop_playback()

    def shutdown(self) -> None:
        self.interrupt_speech()
        if self._audio.is_recording:
            self._audio.stop_push_to_talk()
        if self._tts_thread is not None and self._tts_thread.is_alive():
            self._tts_thread.join(timeout=1.5)
