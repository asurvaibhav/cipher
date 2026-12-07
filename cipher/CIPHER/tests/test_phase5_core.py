"""Phase 5 pure-Python tests: Voice VAD, STT/TTS, VoiceController, memory relevance/stats, and connector extensibility."""

from __future__ import annotations

import struct
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import VoiceConfig  # noqa: E402
from core.conversation import ConversationManager  # noqa: E402
from core.memory import MemoryManager  # noqa: E402
from core.state import ChatRole, CompanionState  # noqa: E402
from core.tool_registry import ToolDefinition, ToolExecutionResult, ToolRegistry, register_phase5_memory_tools  # noqa: E402
from database.storage import SQLiteStorage  # noqa: E402
from integrations.base import BaseConnector, ConnectorRegistry, ConnectorState, ConnectorStatus  # noqa: E402
from integrations.extensibility import (  # noqa: E402
    ConnectorDescriptor,
    ConnectorPluginContext,
    ExtensibleConnectorManager,
)
from security.audit import AuditLogger  # noqa: E402
from security.credentials import CredentialStore  # noqa: E402
from security.permissions import PermissionManager  # noqa: E402
from voice.audio_io import AudioIO, pcm16_to_wav_bytes, wav_bytes_to_pcm_meta  # noqa: E402
from voice.manager import VoiceController  # noqa: E402
from voice.stt_tts import SUPPORTED_TTS_VOICES, OpenAISpeechClient  # noqa: E402
from voice.vad import VoiceActivityDetector  # noqa: E402


def _make_pcm16(amplitude: int, num_samples: int = 320) -> bytes:
    return struct.pack(f"<{num_samples}h", *([amplitude] * num_samples))


class _FakeKeyring:
    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self._store[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self._store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self._store.pop((service, username), None)


@dataclass
class _FakeTranscriptionResult:
    text: str


class _FakeAudioTranscriptions:
    def __init__(self, fail_primary_model: bool = False) -> None:
        self.fail_primary_model = fail_primary_model
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_primary_model and kwargs.get("model") == "gpt-4o-mini-transcribe":
            raise RuntimeError("Invalid model_not_found")
        return _FakeTranscriptionResult(text="Check my unread emails")


class _FakeAudioSpeech:
    def __init__(self, fail_primary_model: bool = False) -> None:
        self.fail_primary_model = fail_primary_model
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_primary_model and kwargs.get("model") == "gpt-4o-mini-tts":
            raise RuntimeError("model unavailable")
        return pcm16_to_wav_bytes(_make_pcm16(1200, 640), sample_rate=16000)


class _FakeAudioNamespace:
    def __init__(self, fail_primary: bool = False) -> None:
        self.transcriptions = _FakeAudioTranscriptions(fail_primary_model=fail_primary)
        self.speech = _FakeAudioSpeech(fail_primary_model=fail_primary)


class _FakeOpenAIAudioClient:
    def __init__(self, fail_primary: bool = False) -> None:
        self.audio = _FakeAudioNamespace(fail_primary=fail_primary)


class _FakeAudioIO:
    def __init__(self, available: bool = True, wav_on_stop: bytes | None = None) -> None:
        self.is_available = available
        self.is_recording = False
        self.wav_on_stop = wav_on_stop
        self.play_calls: list[bytes] = []
        self.stop_playback_calls = 0

    def start_push_to_talk(self, on_auto_stop=None) -> bool:
        self.is_recording = True
        return True

    def stop_push_to_talk(self) -> bytes | None:
        self.is_recording = False
        return self.wav_on_stop

    def play_wav_interruptible(self, wav_bytes: bytes) -> bool:
        self.play_calls.append(wav_bytes)
        return True

    def stop_playback(self) -> None:
        self.stop_playback_calls += 1


class _CustomDemoConnector(BaseConnector):
    name = "custom_demo"
    display_name = "Custom Demo"

    def active_scopes(self) -> list[str]:
        return ["demo.read", "demo.write"] if self._write_enabled else ["demo.read"]

    def connect(self) -> ConnectorStatus:
        return self.verify_connection()

    def verify_connection(self) -> ConnectorStatus:
        return self._mark_verified(account_label="demo@example.com", message="Connected (demo@example.com)")

    def disconnect(self) -> ConnectorStatus:
        return self._mark_disconnected("Disconnected")

    def revoke(self) -> ConnectorStatus:
        return self._mark_disconnected("Revoked")


class TestPhase5VoiceMemoryExtensibility(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.storage = SQLiteStorage(self.tmp_path / "cipher.db")
        self.creds = CredentialStore(env_path=self.tmp_path / ".env", keyring_backend=_FakeKeyring())
        self.creds.set_openai_api_key("sk-testphase5key1234567890")

    def tearDown(self) -> None:
        self.storage.close()
        self.tmp.cleanup()

    def test_vad_and_wav_roundtrip(self) -> None:
        vad = VoiceActivityDetector(sample_rate=16000, rms_threshold=380.0)
        silence = _make_pcm16(0, 320)
        speech = _make_pcm16(1800, 320)

        self.assertFalse(vad.is_speech(b""))
        self.assertFalse(vad.is_speech(silence))
        self.assertTrue(vad.is_speech(speech))

        chunks = [silence, silence, silence, silence, speech, silence, silence, silence, silence]
        filtered = vad.filter_speech_chunks(chunks, padding_chunks=1)
        self.assertEqual(len(filtered), 3)  # 1 pad before + speech + 1 pad after
        self.assertEqual(vad.filter_speech_chunks([silence, silence]), [])

        wav_bytes = pcm16_to_wav_bytes(b"".join(filtered), sample_rate=16000, channels=1)
        pcm_out, sr, ch = wav_bytes_to_pcm_meta(wav_bytes)
        self.assertEqual(sr, 16000)
        self.assertEqual(ch, 1)
        self.assertEqual(pcm_out, b"".join(filtered))

    def test_audio_io_graceful_fallback_when_libraries_absent(self) -> None:
        audio = AudioIO()
        # Should never raise regardless of host audio setup
        avail = audio.is_available
        self.assertIsInstance(avail, bool)
        if not avail:
            with self.assertRaises(RuntimeError):
                audio.start_push_to_talk()
        audio.stop_playback()

    def test_openai_stt_tts_disclosure_and_model_fallback(self) -> None:
        fake_client = _FakeOpenAIAudioClient(fail_primary=True)
        speech = OpenAISpeechClient(self.creds, client_factory=lambda _k: fake_client)
        wav = pcm16_to_wav_bytes(_make_pcm16(1500, 320))

        # Must refuse if privacy disclosure was not accepted
        with self.assertRaises(PermissionError):
            speech.transcribe_wav(wav, disclosed=False)
        with self.assertRaises(PermissionError):
            speech.synthesize_wav("Hello", voice="alloy", disclosed=False)

        # With disclosure, primary failure falls back to whisper-1 and tts-1
        text = speech.transcribe_wav(wav, disclosed=True)
        self.assertEqual(text, "Check my unread emails")
        self.assertEqual([c["model"] for c in fake_client.audio.transcriptions.calls], ["gpt-4o-mini-transcribe", "whisper-1"])

        out_wav = speech.synthesize_wav("Task finished.", voice="verse", disclosed=True)
        self.assertTrue(out_wav.startswith(b"RIFF"))
        self.assertIn("verse", SUPPORTED_TTS_VOICES)
        self.assertEqual([c["model"] for c in fake_client.audio.speech.calls], ["gpt-4o-mini-tts", "tts-1"])
        self.assertEqual(fake_client.audio.speech.calls[0]["voice"], "verse")

    def test_voice_controller_ptt_and_interruptible_tts(self) -> None:
        fake_client = _FakeOpenAIAudioClient()
        speech = OpenAISpeechClient(self.creds, client_factory=lambda _k: fake_client)
        wav = pcm16_to_wav_bytes(_make_pcm16(1500, 320))
        fake_audio = _FakeAudioIO(available=True, wav_on_stop=wav)

        states: list[CompanionState] = []
        transcripts: list[str] = []
        errors: list[str] = []
        transcript_event = threading.Event()

        def _on_transcript(t: str) -> None:
            transcripts.append(t)
            transcript_event.set()

        # Disabled config blocks recording clearly
        ctrl = VoiceController(
            voice_config=VoiceConfig(enabled=False, openai_audio_disclosed=False),
            speech_client=speech,
            audio_io=fake_audio,  # type: ignore[arg-type]
            on_state=states.append,
            on_transcript=_on_transcript,
            on_error=errors.append,
        )
        self.assertFalse(ctrl.begin_push_to_talk())
        self.assertTrue(errors)

        errors.clear()
        # Enabled without disclosure still blocks recording
        ctrl.update_config(VoiceConfig(enabled=True, openai_audio_disclosed=False))
        self.assertFalse(ctrl.begin_push_to_talk())
        self.assertIn("disclosure", errors[-1].lower())

        # Enabled + disclosed records, enters LISTENING, transcribes, emits transcript
        ctrl.update_config(VoiceConfig(enabled=True, openai_audio_disclosed=True, tts_voice="coral"))
        self.assertTrue(ctrl.begin_push_to_talk())
        self.assertIn(CompanionState.LISTENING, states)
        ctrl.end_push_to_talk()
        self.assertTrue(transcript_event.wait(timeout=2.0))
        self.assertEqual(transcripts, ["Check my unread emails"])

        # Async TTS plays audio and can be interrupted
        ctrl.speak_async("Done.")
        deadline = time.monotonic() + 2.0
        while not fake_audio.play_calls and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(fake_audio.play_calls), 1)
        ctrl.interrupt_speech()
        self.assertGreaterEqual(fake_audio.stop_playback_calls, 1)
        ctrl.shutdown()

    def test_memory_relevant_context_stats_snapshot_and_tool(self) -> None:
        mem = MemoryManager(self.storage)
        conv = ConversationManager(self.storage)
        tools = ToolRegistry()
        register_phase5_memory_tools(tools, mem)

        mem.save_preference("deployment_target", "Windows 11 desktop")
        mem.save_preference("coffee_order", "oat latte")
        conv.append_message(ChatRole.USER, "Set up PyInstaller packaging for Windows desktop builds")
        conv.append_message(ChatRole.ASSISTANT, "Let us configure Playwright and PySide6 bundle options.")
        conv.append_message(ChatRole.USER, "What is the weather tomorrow?")
        mem.record_task(
            conversation_id=conv.conversation_id,
            prompt_summary="Run build with sk-secretvalue1234567890",
            status="completed",
            steps_count=1,
            tools_used=["get_current_datetime"],
            result_summary="Done",
        )

        ctx = mem.get_relevant_context("Windows desktop packaging", max_items=3)
        self.assertTrue(any(p["key"] == "deployment_target" for p in ctx["preferences"]))
        self.assertFalse(any(p["key"] == "coffee_order" for p in ctx["preferences"]))
        self.assertGreaterEqual(len(ctx["relevant_messages"]), 1)
        self.assertIn("Windows", ctx["relevant_messages"][0]["content"])

        stats = mem.get_stats()
        self.assertEqual(stats["conversations"], 1)
        self.assertEqual(stats["messages"], 3)
        self.assertEqual(stats["preferences"], 2)
        self.assertEqual(stats["tasks"], 1)

        snapshot = mem.export_safe_snapshot()
        self.assertNotIn("sk-secretvalue", str(snapshot))
        self.assertEqual(snapshot["stats"]["tasks"], 1)

        res = tools.execute("recall_relevant_context", '{"query": "Windows packaging", "max_items": 2}')
        self.assertTrue(res.ok)
        self.assertTrue(res.verified)
        self.assertTrue(res.data["relevant_messages"])

    def test_extensible_connector_registration(self) -> None:
        audit = AuditLogger(self.tmp_path / "audit.jsonl")
        perms = PermissionManager(audit=audit, data_dir=self.tmp_path)
        tools = ToolRegistry()
        reg = ConnectorRegistry()
        ext = ExtensibleConnectorManager(reg)

        ctx = ConnectorPluginContext(
            credentials=self.creds,
            storage=self.storage,
            permissions=perms,
            tools=tools,
        )

        def _register_demo_tools(tr: ToolRegistry, conn: BaseConnector) -> None:
            tr.register(
                ToolDefinition(
                    name="custom_demo_ping",
                    description="Ping custom demo connector",
                    parameters={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
                    handler=lambda _args: ToolExecutionResult(ok=True, verified=True, data={"connector": conn.name}),
                )
            )

        desc = ConnectorDescriptor(
            name="custom_demo",
            display_name="Custom Demo",
            auth_type="oauth2_pkce",
            implemented=True,
            factory=lambda c: _CustomDemoConnector(c.credentials, c.storage, c.permissions),
            register_tools=_register_demo_tools,
        )
        conn = ext.register_descriptor(desc, context=ctx)
        self.assertIsNotNone(conn)
        assert conn is not None
        st = conn.connect()
        self.assertTrue(st.connected)

        ping = tools.execute("custom_demo_ping", "{}")
        self.assertTrue(ping.ok)
        self.assertEqual(ping.data["connector"], "custom_demo")

        statuses = {s.name: s for s in ext.list_statuses_with_extensions()}
        self.assertEqual(statuses["custom_demo"].state, ConnectorState.CONNECTED)
        self.assertEqual(statuses["notion"].state, ConnectorState.NOT_IMPLEMENTED)
        self.assertEqual(statuses["notion"].message, "Not implemented")


if __name__ == "__main__":
    unittest.main()
