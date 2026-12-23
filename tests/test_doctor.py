"""Step 16g: tests for ``python -m src.doctor`` (all probes mocked)."""
from __future__ import annotations

import io
import json
import sys
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import doctor
from doctor import Check


def _wav_bytes(seconds: float = 0.25, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


# ── environment / voice ──────────────────────────────────────────────────────

class TestEnvAndVoice:
    def test_env_keys_ok(self):
        checks = doctor.check_env_keys({
            "FISH_API_KEY": "sk-fish-123", "GEMINI_API_KEY": "gm-123"})
        assert [c.status for c in checks] == [doctor.OK, doctor.OK]

    def test_env_keys_placeholder_is_red(self):
        checks = doctor.check_env_keys({"FISH_API_KEY": "your_fish_api_key_here"})
        assert checks[0].status == doctor.FAIL
        assert checks[0].required

    def test_gemini_missing_is_only_a_warning(self):
        checks = doctor.check_env_keys({"FISH_API_KEY": "sk-fish-123"})
        assert checks[1].status == doctor.WARN
        assert not checks[1].required

    def test_env_voice_id_wins(self, tmp_path):
        personality = tmp_path / "personality.json"
        personality.write_text(json.dumps({"voice_id": "fromfile"}), encoding="utf-8")
        check = doctor.check_voice_id(
            {"FISH_VOICE_ID": "fromenv"}, personality)
        assert check.status == doctor.OK
        assert "fromenv" in check.detail
        assert "FISH_VOICE_ID" in check.detail

    def test_personality_voice_id_used(self, tmp_path):
        personality = tmp_path / "personality.json"
        personality.write_text(json.dumps({"voice_id": "voice-42"}), encoding="utf-8")
        check = doctor.check_voice_id({}, personality)
        assert check.status == doctor.OK
        assert "voice-42" in check.detail

    def test_missing_voice_id_is_a_required_failure(self, tmp_path):
        personality = tmp_path / "personality.json"
        personality.write_text(json.dumps({"voice_id": ""}), encoding="utf-8")
        check = doctor.check_voice_id({}, personality)
        assert check.status == doctor.FAIL
        assert check.required
        assert "personality.json" in check.detail

    def test_invalid_voice_id_explains_the_rule(self, tmp_path):
        personality = tmp_path / "personality.json"
        personality.write_text(
            json.dumps({"voice_id": "not a valid id!"}), encoding="utf-8")
        check = doctor.check_voice_id({}, personality)
        assert check.status == doctor.FAIL
        assert "1-128" in check.detail

    def test_voice_url_is_extracted(self, tmp_path):
        personality = tmp_path / "personality.json"
        personality.write_text(
            json.dumps({"voice_id": "https://fish.audio/m/AbC-123/"}), encoding="utf-8")
        check = doctor.check_voice_id({}, personality)
        assert check.status == doctor.OK
        assert "AbC-123" in check.detail

    def test_default_voice_fallback_downgrades_to_warning(self, tmp_path):
        personality = tmp_path / "personality.json"
        personality.write_text(json.dumps({"voice_id": ""}), encoding="utf-8")
        check = doctor.check_voice_id(
            {"FISH_DEFAULT_VOICE_FALLBACK": "1"}, personality)
        assert check.status == doctor.WARN
        assert not check.required


class TestTtsModel:
    def test_known_model_ok(self):
        assert doctor.check_tts_model("s2-pro").status == doctor.OK

    def test_unknown_model_is_a_warning(self):
        check = doctor.check_tts_model("s2.1-pro-free")
        assert check.status == doctor.WARN
        assert "s2-pro" in check.detail


# ── network probes ───────────────────────────────────────────────────────────

class TestNetworkProbes:
    def test_ollama_lists_models(self):
        body = json.dumps({"models": [{"name": "miny:latest"}]}).encode()
        check = doctor.check_ollama(get=lambda url, timeout: (200, body))
        assert check.status == doctor.OK
        assert "miny:latest" in check.detail
        assert not check.required

    def test_ollama_unreachable_is_optional_warning(self):
        def boom(url, timeout):
            raise OSError("refused")
        check = doctor.check_ollama(get=boom)
        assert check.status == doctor.WARN
        assert not check.required

    def test_gemini_ok(self):
        seen = {}

        def post(url, payload, headers, timeout):
            seen.update(url=url, payload=payload, headers=headers)
            return 200, b"{}"

        check = doctor.check_gemini("gm-key", "gemini-3.5-flash", post=post)
        assert check.status == doctor.OK
        assert seen["headers"]["x-goog-api-key"] == "gm-key"
        assert seen["payload"]["generationConfig"]["maxOutputTokens"] == 1

    def test_gemini_http_error_is_red(self):
        check = doctor.check_gemini(
            "gm-key", "m", post=lambda *a, **k: (500, b"nope"))
        assert check.status == doctor.FAIL
        assert check.required

    def test_gemini_without_key_is_skipped(self):
        assert doctor.check_gemini("", "m").status == doctor.SKIP


class _FakeTts:
    def __init__(self, data: bytes | Exception):
        self.data = data
        self.calls = []
        self.tts = self  # mirrors FishAudio().tts.convert(...)

    def convert(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class TestTtsLive:
    def test_real_call_shape(self, tmp_path):
        client = _FakeTts(_wav_bytes(0.25))
        check = doctor.check_tts_live(
            "sk", "voice-1", "s2-pro", client=client, tmp_dir=tmp_path)
        assert check.status == doctor.OK
        assert "bytes" in check.detail and "0.25s" in check.detail
        # reference_id only when a voice is configured.
        assert client.calls[0]["reference_id"] == "voice-1"
        assert client.calls[0]["format"] == "wav"
        saved = list(tmp_path.glob("*.wav"))
        assert saved and saved[0].read_bytes() == _wav_bytes(0.25)

    def test_no_voice_omits_reference_id(self, tmp_path):
        client = _FakeTts(_wav_bytes())
        doctor.check_tts_live("sk", "", "s2-pro", client=client, tmp_dir=tmp_path)
        assert "reference_id" not in client.calls[0]

    def test_does_not_play_unless_asked(self, tmp_path):
        played = []
        doctor.check_tts_live(
            "sk", "v", "m", client=_FakeTts(_wav_bytes()), tmp_dir=tmp_path,
            play=False, play_file=played.append)
        assert played == []

    def test_plays_when_asked(self, tmp_path):
        played = []
        check = doctor.check_tts_live(
            "sk", "v", "m", client=_FakeTts(_wav_bytes()), tmp_dir=tmp_path,
            play=True, play_file=lambda p: played.append(p) or "played")
        assert played
        assert "played" in check.detail

    def test_api_error_is_red(self, tmp_path):
        check = doctor.check_tts_live(
            "sk", "v", "m", client=_FakeTts(RuntimeError("HTTP 400")),
            tmp_dir=tmp_path)
        assert check.status == doctor.FAIL
        assert "HTTP 400" in check.detail

    def test_missing_key_is_red(self, tmp_path):
        assert doctor.check_tts_live("", "v", "m").status == doctor.FAIL

    def test_wav_duration_handles_streamed_sizes(self):
        data = bytearray(_wav_bytes(0.5))
        data[4:8] = b"\xff\xff\xff\xff"          # streaming RIFF size
        idx = bytes(data).find(b"data")
        data[idx + 4:idx + 8] = b"\xff\xff\xff\xff"  # streaming data size
        assert doctor._wav_seconds(bytes(data)) == pytest.approx(0.5, abs=0.01)


# ── local assets ─────────────────────────────────────────────────────────────

class TestLocalAssets:
    def test_vrm_present(self, tmp_path):
        characters = tmp_path / "characters"
        characters.mkdir()
        (characters / "MIMI2.vrm").write_bytes(b"glTF\x02\x00\x00\x00" + b"\x00" * 5000)
        check = doctor.check_vrm_asset(tmp_path)
        assert check.status == doctor.OK
        assert "MIMI2.vrm" in check.detail

    def test_lfs_pointer_tells_you_to_pull(self, tmp_path):
        characters = tmp_path / "characters"
        characters.mkdir()
        (characters / "model.vrm").write_bytes(
            b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 123\n")
        check = doctor.check_vrm_asset(tmp_path)
        assert check.status == doctor.FAIL
        assert "git lfs pull" in check.detail

    def test_no_vrm_is_red(self, tmp_path):
        assert doctor.check_vrm_asset(tmp_path).status == doctor.FAIL

    def test_whisper_cache_hit(self, tmp_path):
        (tmp_path / "models--Systran--faster-whisper-small").mkdir()
        check = doctor.check_whisper(
            "small", cache_dir=tmp_path, resolve=lambda: ("small", "cpu", "int8"))
        assert check.status == doctor.OK

    def test_whisper_cache_miss_is_red(self, tmp_path):
        check = doctor.check_whisper(
            "small", cache_dir=tmp_path, resolve=lambda: ("small", "cpu", "int8"))
        assert check.status == doctor.FAIL

    def test_whisper_other_size_is_a_warning(self, tmp_path):
        (tmp_path / "models--Systran--faster-whisper-tiny").mkdir()
        check = doctor.check_whisper(
            "large-v3", cache_dir=tmp_path,
            resolve=lambda: ("large-v3", "cuda", "float16"))
        assert check.status == doctor.WARN
        assert not check.required

    def test_audio_devices_split_input_and_output(self):
        checks = doctor.check_audio_devices([
            {"name": "Speakers", "max_output_channels": 2, "max_input_channels": 0},
            {"name": "Mic", "max_output_channels": 0, "max_input_channels": 1},
        ])
        assert [c.name for c in checks] == ["audio output", "audio input"]
        assert all(c.status == doctor.OK for c in checks)

    def test_no_audio_devices_is_red(self):
        checks = doctor.check_audio_devices([])
        assert all(c.status == doctor.FAIL and c.required for c in checks)

    def test_data_dir_writable(self, tmp_path):
        target = tmp_path / "nested" / "state"
        check = doctor.check_data_dir(target)
        assert check.status == doctor.OK
        assert not (target / ".doctor_write_test").exists()

    def test_data_dir_file_is_red(self, tmp_path):
        blocker = tmp_path / "state"
        blocker.write_text("not a dir", encoding="utf-8")
        assert doctor.check_data_dir(blocker).status == doctor.FAIL

    def test_config_ok_and_red(self):
        class Cfg:
            persona = {"name": "Evelyn"}
            llm_provider = "gemini"
            gemini_model = "gemini-3.5-flash"
        assert doctor.check_config(factory=lambda: Cfg()).status == doctor.OK

        def boom():
            raise ValueError("bad json")
        check = doctor.check_config(factory=boom)
        assert check.status == doctor.FAIL
        assert "bad json" in check.detail

    def test_protocol_agreement(self, tmp_path):
        check = doctor.check_protocol(tmp_path, read_js=lambda p: "protocol: 1,")
        assert check.status == doctor.OK

    def test_protocol_mismatch_is_red(self, tmp_path):
        check = doctor.check_protocol(tmp_path, read_js=lambda p: "protocol: 2,")
        assert check.status == doctor.FAIL

    def test_protocol_missing_js_is_optional_warning(self, tmp_path):
        def missing(path):
            raise FileNotFoundError(path)
        check = doctor.check_protocol(tmp_path, read_js=missing)
        assert check.status == doctor.WARN
        assert not check.required


# ── report / exit code ───────────────────────────────────────────────────────

class TestReport:
    def test_table_has_rows_and_summary(self):
        text = doctor.format_report([
            Check("one", doctor.OK, "fine"),
            Check("two", doctor.FAIL, "broken"),
            Check("three", doctor.WARN, "meh", required=False),
        ])
        assert "STATUS" in text and "CHECK" in text
        assert "1 ok, 1 warn, 1 failed" in text
        assert "required failure(s): two" in text

    def test_colour_only_when_asked(self):
        checks = [Check("one", doctor.FAIL, "broken")]
        assert "\x1b[" not in doctor.format_report(checks, colour=False)
        assert "\x1b[31m" in doctor.format_report(checks, colour=True)

    def test_optional_warning_is_tagged(self):
        text = doctor.format_report([Check("net", doctor.WARN, "x", required=False)])
        assert "[optional]" in text


class TestMainExitCode:
    def test_required_failure_exits_nonzero(self, monkeypatch, capsys):
        monkeypatch.setattr(doctor, "run_checks",
                            lambda **kw: [Check("voice", doctor.FAIL, "missing")])
        assert doctor.main(["--color", "never"]) == 1
        assert "missing" in capsys.readouterr().out

    def test_optional_warning_exits_zero(self, monkeypatch):
        monkeypatch.setattr(doctor, "run_checks", lambda **kw: [
            Check("ollama", doctor.WARN, "down", required=False),
            Check("voice", doctor.OK, "ok"),
        ])
        assert doctor.main(["--color", "never"]) == 0

    def test_json_output(self, monkeypatch, capsys):
        monkeypatch.setattr(doctor, "run_checks", lambda **kw: [
            Check("voice", doctor.OK, "fine")])
        assert doctor.main(["--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload[0]["name"] == "voice"
        assert payload[0]["status"] == "ok"

    def test_opt_in_flags_are_forwarded(self, monkeypatch):
        seen = {}

        def fake_run(**kwargs):
            seen.update(kwargs)
            return []

        monkeypatch.setattr(doctor, "run_checks", fake_run)
        doctor.main(["--tts", "--play", "--llm", "--timeout", "1.5"])
        assert seen["with_tts"] is True
        assert seen["play"] is True
        assert seen["with_llm"] is True
        assert seen["timeout"] == 1.5
