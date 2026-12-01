#!/usr/bin/env python3
import io
import math
import os
import stat
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

import atis_relay_ctl as ctl
import atis_relay_devices as devices
import pi_atc_cli
import pi_atc_config as config
import pi_atc_state as state


TOKEN = "desktop-secret-station-token"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CLIP_STATS = {"peak_dbfs": 0.0, "near_full_frac": 0.02, "speech_rms_dbfs": -6.0}
NEAR_FULL_STATS = {"peak_dbfs": -3.0, "near_full_frac": 0.002, "speech_rms_dbfs": -10.0}
QUIET_STATS = {"peak_dbfs": -18.0, "near_full_frac": 0.0, "speech_rms_dbfs": -32.0}
HOLD_STATS = {"peak_dbfs": -6.0, "near_full_frac": 0.0, "speech_rms_dbfs": -14.0}
DEAD_STATS = {"peak_dbfs": -50.0, "near_full_frac": 0.0, "speech_rms_dbfs": -60.0}


def _write_pcm16(path, samples, rate=16000):
    data = b"".join(
        int(max(-32768, min(32767, round(value)))).to_bytes(2, "little", signed=True)
        for value in samples
    )
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(data)


def _sine_samples(amplitude, seconds=1, rate=16000, freq=1000):
    return [
        amplitude * 32767.0 * math.sin(2 * math.pi * freq * i / rate)
        for i in range(int(rate * seconds))
    ]


class ParseRtlGainTest(unittest.TestCase):
    def test_auto_and_blank_are_auto(self):
        self.assertEqual(devices.parse_rtl_gain(None), "auto")
        self.assertEqual(devices.parse_rtl_gain(""), "auto")
        self.assertEqual(devices.parse_rtl_gain("  "), "auto")
        self.assertEqual(devices.parse_rtl_gain("auto"), "auto")
        self.assertEqual(devices.parse_rtl_gain("Auto"), "auto")
        self.assertEqual(devices.parse_rtl_gain(" AUTO "), "auto")
        self.assertEqual(devices.parse_rtl_gain("tuner"), "tuner")
        self.assertEqual(devices.parse_rtl_gain("Tuner"), "tuner")

    def test_numeric_tuner_values(self):
        self.assertEqual(devices.parse_rtl_gain("28"), "28")
        self.assertEqual(devices.parse_rtl_gain("28.0"), "28")
        self.assertEqual(devices.parse_rtl_gain(28), "28")
        self.assertEqual(devices.parse_rtl_gain("19.7"), "19.7")
        self.assertEqual(devices.parse_rtl_gain(" 20.7 "), "20.7")
        self.assertEqual(devices.parse_rtl_gain("49.6"), "49.6")
        self.assertEqual(devices.parse_rtl_gain("0"), "0")

    def test_invalid_values(self):
        self.assertIsNone(devices.parse_rtl_gain("20"))
        self.assertIsNone(devices.parse_rtl_gain("99"))
        self.assertIsNone(devices.parse_rtl_gain("28.1"))
        self.assertIsNone(devices.parse_rtl_gain("loud"))
        self.assertIsNone(devices.parse_rtl_gain("28dB"))


class RtlFmCommandTest(unittest.TestCase):
    def test_auto_passes_default_gain(self):
        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            args = devices.rtl_fm_argv(126.9, 16000, "auto")

        self.assertEqual(args, [
            "rtl_fm", "-f", "126.9M", "-M", "am", "-E", "dc", "-g", "28",
            "-s", "24000", "-r", "16000", "-",
        ])

    def test_tuner_omits_gain(self):
        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            args = devices.rtl_fm_argv(126.9, 16000, "tuner")

        self.assertNotIn("-g", args)
        self.assertIn("-E", args)
        self.assertEqual(args[args.index("-E") + 1], "dc")

    def test_numeric_gain_is_passed(self):
        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            args = devices.rtl_fm_argv("126.9", 16000, "28")

        self.assertEqual(args[args.index("-g") + 1], "28")
        self.assertIn("-E", args)
        self.assertEqual(args[args.index("-E") + 1], "dc")

        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            args = devices.rtl_fm_argv("126.9", 16000, "19.7")

        self.assertEqual(args[args.index("-g") + 1], "19.7")

    def test_invalid_gain_falls_back_to_auto_and_warns(self):
        buf = io.StringIO()

        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            with redirect_stdout(buf):
                args = devices.rtl_fm_argv(126.9, 16000, "99")

        self.assertEqual(args[args.index("-g") + 1], "28")
        self.assertIn("-E", args)
        self.assertIn("RTL_GAIN=99", buf.getvalue())
        self.assertIn("using auto", buf.getvalue())

    def test_pipe_command_uses_argv(self):
        with patch.object(devices, "rtl_fm_path", return_value="/opt/pi-atc/rtl-sdr/bin/rtl_fm"):
            cmd = devices.rtl_fm_pipe_command(
                126.9, 16000, 5, "/tmp/out.wav", gain="28", timeout_seconds=13,
            )

        self.assertIn(
            "timeout 13 /opt/pi-atc/rtl-sdr/bin/rtl_fm -f 126.9M -M am -E dc -g 28 -s 24000 -r 16000 - | ",
            cmd,
        )
        self.assertIn("-t 5 -f s16le -ar 16000 -ac 1 -i - /tmp/out.wav", cmd)

    def test_pipe_command_auto_uses_default_gain(self):
        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            cmd = devices.rtl_fm_pipe_command(
                126.9, 16000, 5, "/tmp/out.wav", gain="auto", timeout_seconds=13,
            )

        self.assertIn("rtl_fm -f 126.9M -M am -E dc -g 28 -s 24000 -r 16000 - | ", cmd)

    def test_pipe_command_tuner_omits_gain(self):
        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            cmd = devices.rtl_fm_pipe_command(
                126.9, 16000, 5, "/tmp/out.wav", gain="tuner", timeout_seconds=13,
            )

        self.assertIn("rtl_fm -f 126.9M -M am -E dc -s 24000 -r 16000 - | ", cmd)
        self.assertNotIn(" -g ", cmd)

    def test_radio_test_passes_gain(self):
        seen = []

        def fake_run(cmd, **_kwargs):
            seen.append(cmd)
            return MagicMock(returncode=1, stdout="", stderr="")

        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            with patch.object(devices.subprocess, "run", side_effect=fake_run):
                devices.test_capture("sdr", kind="sdr", freq="126.9", seconds=1, gain="28")

        self.assertEqual(len(seen), 1)
        self.assertIn(" rtl_fm -f 126.9M -M am -E dc -g 28 ", seen[0])


class GainPersistenceTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.env_file = os.path.join(self.tmpdir.name, "env")
        self.state_dir = os.path.join(self.tmpdir.name, "state")
        os.makedirs(self.state_dir, exist_ok=True)
        self.env_patch = patch.dict(os.environ, {
            "PI_ATC_ENV_FILE": self.env_file,
            "PI_ATC_STATE_DIR": self.state_dir,
        })
        self.env_patch.start()
        self.restarts = []

    def tearDown(self):
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def restart(self, names=None):
        self.restarts.append(list(names) if names else ["default"])

    def test_save_desktop_settings_writes_gain_and_public_config(self):
        config.save_desktop_settings(
            self.env_file,
            [("KMYF", "126.9")],
            {"KMYF": TOKEN},
            rtl_gain="28.0",
        )
        data = config.read_env_file(self.env_file)
        self.assertEqual(data["RTL_GAIN"], "28")
        self.assertEqual(stat.S_IMODE(os.stat(self.env_file).st_mode), 0o640)
        public = config.read_public_config()
        self.assertEqual(public["rtl_gain"], "28")
        with open(config.public_config_path()) as public_file:
            self.assertNotIn(TOKEN, public_file.read())

    def test_save_desktop_settings_keeps_gain_when_omitted(self):
        config.save_desktop_settings(
            self.env_file,
            [("KMYF", "126.9")],
            {"KMYF": TOKEN},
            rtl_gain="25.4",
        )
        config.save_desktop_settings(
            self.env_file,
            [("KMYF", "126.9")],
            {"KMYF": TOKEN},
        )
        data = config.read_env_file(self.env_file)
        self.assertEqual(data["RTL_GAIN"], "25.4")

    def test_invalid_saved_gain_becomes_auto(self):
        config.save_desktop_settings(
            self.env_file,
            [("KMYF", "126.9")],
            {"KMYF": TOKEN},
            rtl_gain="99",
        )
        self.assertEqual(config.read_env_file(self.env_file)["RTL_GAIN"], "auto")
        self.assertEqual(config.read_public_config()["rtl_gain"], "auto")

    def test_set_gain_saves_and_restarts(self):
        stdout = io.StringIO()
        code = pi_atc_cli.cmd_set_gain(
            ["set-gain", "28"],
            stdout=stdout,
            restart_fn=self.restart,
            path=self.env_file,
        )
        self.assertEqual(code, 0)
        self.assertIn("tuner gain saved", stdout.getvalue())
        self.assertEqual(config.read_env_file(self.env_file)["RTL_GAIN"], "28")
        self.assertEqual(config.read_public_config()["rtl_gain"], "28")
        self.assertTrue(self.restarts)

        stdout = io.StringIO()
        code = pi_atc_cli.cmd_set_gain(
            ["set-gain", "auto"],
            stdout=stdout,
            restart_fn=self.restart,
            path=self.env_file,
        )
        self.assertEqual(code, 0)
        self.assertEqual(config.read_env_file(self.env_file)["RTL_GAIN"], "auto")
        self.assertEqual(len(self.restarts), 2)

        stdout = io.StringIO()
        code = pi_atc_cli.cmd_set_gain(
            ["set-gain", "tuner"],
            stdout=stdout,
            restart_fn=self.restart,
            path=self.env_file,
        )
        self.assertEqual(code, 0)
        self.assertEqual(config.read_env_file(self.env_file)["RTL_GAIN"], "tuner")
        self.assertEqual(config.read_public_config()["rtl_gain"], "tuner")

    def test_set_gain_rejects_invalid_without_writing(self):
        stdout = io.StringIO()
        code = pi_atc_cli.cmd_set_gain(
            ["set-gain", "20"],
            stdout=stdout,
            restart_fn=self.restart,
            path=self.env_file,
        )
        self.assertEqual(code, 1)
        self.assertIn("tuner gain must be auto", stdout.getvalue())
        self.assertFalse(os.path.exists(self.env_file))
        self.assertEqual(self.restarts, [])

    def test_set_gain_requires_a_value(self):
        stdout = io.StringIO()
        code = pi_atc_cli.main(
            ["set-gain"],
            stdout=stdout,
            restart_fn=self.restart,
            env_file=self.env_file,
        )
        self.assertEqual(code, 1)
        self.assertIn("set-gain requires", stdout.getvalue())
        self.assertEqual(self.restarts, [])

    def test_install_config_copies_gain(self):
        src = os.path.join(self.tmpdir.name, "incoming.env")
        with open(src, "w") as f:
            f.write("STATIONS=KMYF:126.9\nSTATION_TOKENS=KMYF:%s\nRTL_GAIN=29.7\n" % TOKEN)
        os.chmod(src, 0o600)

        with patch("os.geteuid", return_value=0):
            code = ctl.main(["install-config", src])

        self.assertEqual(code, 0)
        self.assertEqual(config.read_env_file(self.env_file)["RTL_GAIN"], "29.7")
        self.assertEqual(config.read_public_config()["rtl_gain"], "29.7")

    def test_status_shows_mode_and_gain(self):
        environ = {
            "RTL_GAIN": "auto",
            "PI_ATC_ENV_FILE": self.env_file,
            "PI_ATC_STATE_DIR": self.state_dir,
            "STATIONS": "",
            "STATION_TOKEN": "",
            "ATIS_RELAY_URL": "https://atisrelay.com",
        }
        stdout = io.StringIO()

        with patch.dict(os.environ, environ, clear=False):
            code = pi_atc_cli.cmd_status(stdout=stdout, environ=environ)

        self.assertEqual(code, 0)
        self.assertIn("tuner gain: auto 28", stdout.getvalue())

        state.write_auto_gain_state("25.4", 0)
        stdout = io.StringIO()

        with patch.dict(os.environ, environ, clear=False):
            pi_atc_cli.cmd_status(stdout=stdout, environ=environ)

        self.assertIn("tuner gain: auto 25.4", stdout.getvalue())

        environ = dict(environ)
        environ["RTL_GAIN"] = "tuner"
        stdout = io.StringIO()

        with patch.dict(os.environ, environ, clear=False):
            pi_atc_cli.cmd_status(stdout=stdout, environ=environ)

        self.assertIn("tuner gain: tuner auto", stdout.getvalue())

        environ["RTL_GAIN"] = "28"
        stdout = io.StringIO()

        with patch.dict(os.environ, environ, clear=False):
            pi_atc_cli.cmd_status(stdout=stdout, environ=environ)

        self.assertIn("tuner gain: 28", stdout.getvalue())


class AutoGainChoiceTest(unittest.TestCase):
    def test_step_down_on_clipping(self):
        gain, reason = devices.choose_auto_gain("28", CLIP_STATS, 3)
        self.assertEqual(gain, "25.4")
        self.assertEqual(reason, "clipping")

    def test_step_down_on_peak_at_threshold(self):
        gain, reason = devices.choose_auto_gain("28", {
            "peak_dbfs": -1.0,
            "near_full_frac": 0.0,
            "speech_rms_dbfs": -8.0,
        }, 3)
        self.assertEqual(gain, "25.4")
        self.assertEqual(reason, "clipping")

    def test_step_down_on_near_full_scale(self):
        gain, reason = devices.choose_auto_gain("28", NEAR_FULL_STATS, 3)
        self.assertEqual(gain, "25.4")
        self.assertEqual(reason, "clipping")

    def test_step_up_on_quiet(self):
        gain, reason = devices.choose_auto_gain("28", QUIET_STATS, 3)
        self.assertEqual(gain, "29.7")
        self.assertEqual(reason, "quiet")

    def test_hysteresis_holds_until_enough_clips(self):
        for clips in range(devices.MIN_CLIPS_BETWEEN_GAIN_CHANGES):
            gain, reason = devices.choose_auto_gain("28", CLIP_STATS, clips)
            self.assertEqual((gain, reason), ("28", None))

            gain, reason = devices.choose_auto_gain("28", QUIET_STATS, clips)
            self.assertEqual((gain, reason), ("28", None))

    def test_healthy_audio_does_not_change(self):
        gain, reason = devices.choose_auto_gain("28", HOLD_STATS, 3)
        self.assertEqual((gain, reason), ("28", None))

    def test_dead_air_does_not_step_up(self):
        gain, reason = devices.choose_auto_gain("28", DEAD_STATS, 3)
        self.assertEqual((gain, reason), ("28", None))

    def test_clip_and_quiet_regions_do_not_overlap(self):
        gain, reason = devices.choose_auto_gain("28", HOLD_STATS, 3)
        self.assertIsNone(reason)
        self.assertLess(HOLD_STATS["peak_dbfs"], devices.CLIP_PEAK_DBFS)
        self.assertLessEqual(HOLD_STATS["near_full_frac"], devices.CLIP_NEAR_FULL_FRAC)
        self.assertGreaterEqual(HOLD_STATS["peak_dbfs"], devices.QUIET_PEAK_DBFS)

    def test_clamp_at_minimum(self):
        gain, reason = devices.choose_auto_gain("0", CLIP_STATS, 3)
        self.assertEqual((gain, reason), ("0", None))

    def test_clamp_at_maximum(self):
        gain, reason = devices.choose_auto_gain("49.6", QUIET_STATS, 3)
        self.assertEqual((gain, reason), ("49.6", None))

    def test_step_rtl_gain_clamps_to_table(self):
        self.assertEqual(devices.step_rtl_gain("0", -1), "0")
        self.assertEqual(devices.step_rtl_gain("49.6", 1), "49.6")
        self.assertEqual(devices.step_rtl_gain("28", -1), "25.4")
        self.assertEqual(devices.step_rtl_gain("28", 1), "29.7")
        self.assertEqual(devices.MIN_CLIPS_BETWEEN_GAIN_CHANGES, 3)
        self.assertEqual(devices.DEFAULT_AUTO_GAIN, "28")


class WavLevelStatsTest(unittest.TestCase):
    def test_clipping_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "clip.wav")
            _write_pcm16(path, [32767] * 16000)
            stats = devices.wav_level_stats(path)

        self.assertGreaterEqual(stats["peak_dbfs"], -0.1)
        self.assertGreater(stats["near_full_frac"], devices.CLIP_NEAR_FULL_FRAC)
        self.assertGreater(stats["speech_rms_dbfs"], -1.0)

    def test_quiet_speech_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "quiet.wav")
            _write_pcm16(path, _sine_samples(0.025))
            stats = devices.wav_level_stats(path)

        self.assertLess(stats["peak_dbfs"], devices.QUIET_PEAK_DBFS)
        self.assertGreater(stats["peak_dbfs"], devices.DEAD_AIR_PEAK_DBFS)
        self.assertLess(stats["speech_rms_dbfs"], devices.QUIET_SPEECH_RMS_DBFS)
        self.assertEqual(stats["near_full_frac"], 0.0)

    def test_missing_file_is_silence(self):
        stats = devices.wav_level_stats("/tmp/atis-relay-missing.wav")
        self.assertEqual(stats["peak_dbfs"], devices.SILENCE_DBFS)
        self.assertEqual(stats["near_full_frac"], 0.0)
        self.assertEqual(stats["speech_rms_dbfs"], devices.SILENCE_DBFS)


class AutoGainStateTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {
            "PI_ATC_STATE_DIR": self.tmpdir.name,
            "RTL_GAIN": "auto",
        }, clear=False)
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_fresh_install_starts_at_28(self):
        data = state.read_auto_gain_state()
        self.assertEqual(data["gain"], "28")
        self.assertEqual(data["clips_since_change"], 0)

    def test_write_and_read_roundtrip(self):
        written = state.write_auto_gain_state("25.4", 2)
        self.assertEqual(written["gain"], "25.4")
        self.assertEqual(written["clips_since_change"], 2)
        data = state.read_auto_gain_state()
        self.assertEqual(data["gain"], "25.4")
        self.assertEqual(data["clips_since_change"], 2)

    def test_invalid_stored_gain_falls_back(self):
        state.write_json_atomic(state.state_path(state.RTL_GAIN_FILE), {
            "gain": "99",
            "clips_since_change": 4,
        })
        data = state.read_auto_gain_state()
        self.assertEqual(data["gain"], "28")
        self.assertEqual(data["clips_since_change"], 4)

    def test_report_modes(self):
        report = state.rtl_gain_report({"RTL_GAIN": "auto"})
        self.assertEqual(report, {"mode": "auto", "gain": "28"})
        state.write_auto_gain_state("25.4")
        report = state.rtl_gain_report({"RTL_GAIN": "auto"})
        self.assertEqual(report, {"mode": "auto", "gain": "25.4"})
        report = state.rtl_gain_report({"RTL_GAIN": "tuner"})
        self.assertEqual(report, {"mode": "tuner", "gain": None})
        report = state.rtl_gain_report({"RTL_GAIN": "19.7"})
        self.assertEqual(report, {"mode": "fixed", "gain": "19.7"})


class AutoGainAdjustTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {
            "PI_ATC_STATE_DIR": self.tmpdir.name,
            "RTL_GAIN": "auto",
            "CAPTURE_KIND": "sdr",
        }, clear=False)
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def _capture(self, gain="auto"):
        seen = []

        def fake_run(cmd, **_kwargs):
            seen.append(cmd)
            return MagicMock(returncode=0, stdout=b"", stderr=b"")

        import audio_uploader

        with patch.dict(os.environ, {"RTL_GAIN": gain}, clear=False):
            with patch.object(audio_uploader.subprocess, "run", side_effect=fake_run):
                with patch.object(audio_uploader.os.path, "exists", return_value=True):
                    with patch.object(audio_uploader.os.path, "getsize", return_value=audio_uploader.MIN_WAV_BYTES + 1):
                        with redirect_stdout(io.StringIO()) as buf:
                            audio_uploader.record_wav("/tmp/out.wav", "126.9")

        return seen, buf.getvalue()

    def test_adjust_steps_down_on_clipping_after_enough_clips(self):
        import audio_uploader
        path = os.path.join(self.tmpdir.name, "clip.wav")
        _write_pcm16(path, [32767] * 16000)
        state.write_auto_gain_state("28", 3)
        with redirect_stdout(io.StringIO()) as buf:
            changed = audio_uploader.adjust_auto_gain(path)

        self.assertEqual(changed, "25.4")
        self.assertIn("[gain] 28 -> 25.4 (clipping", buf.getvalue())
        data = state.read_auto_gain_state()
        self.assertEqual(data["gain"], "25.4")
        self.assertEqual(data["clips_since_change"], 0)

    def test_adjust_steps_up_on_quiet_after_enough_clips(self):
        import audio_uploader
        path = os.path.join(self.tmpdir.name, "quiet.wav")
        _write_pcm16(path, _sine_samples(0.025))
        state.write_auto_gain_state("28", 3)
        with redirect_stdout(io.StringIO()) as buf:
            changed = audio_uploader.adjust_auto_gain(path)

        self.assertEqual(changed, "29.7")
        self.assertIn("[gain] 28 -> 29.7 (quiet", buf.getvalue())
        self.assertEqual(state.read_auto_gain_state()["gain"], "29.7")
        self.assertEqual(state.read_auto_gain_state()["clips_since_change"], 0)

    def test_hysteresis_prevents_immediate_oscillation(self):
        import audio_uploader
        clip = os.path.join(self.tmpdir.name, "clip.wav")
        quiet = os.path.join(self.tmpdir.name, "quiet.wav")
        _write_pcm16(clip, [32767] * 16000)
        _write_pcm16(quiet, _sine_samples(0.025))
        state.write_auto_gain_state("28", 3)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(audio_uploader.adjust_auto_gain(clip), "25.4")
            self.assertIsNone(audio_uploader.adjust_auto_gain(quiet))
            self.assertIsNone(audio_uploader.adjust_auto_gain(quiet))
            self.assertIsNone(audio_uploader.adjust_auto_gain(quiet))
            self.assertEqual(audio_uploader.adjust_auto_gain(quiet), "28")

        data = state.read_auto_gain_state()
        self.assertEqual(data["gain"], "28")
        self.assertEqual(data["clips_since_change"], 0)

    def test_fixed_and_tuner_modes_do_not_adjust(self):
        import audio_uploader
        path = os.path.join(self.tmpdir.name, "clip.wav")
        _write_pcm16(path, [32767] * 16000)
        state.write_auto_gain_state("28", 3)

        with patch.dict(os.environ, {"RTL_GAIN": "28"}, clear=False):
            self.assertIsNone(audio_uploader.adjust_auto_gain(path))

        with patch.dict(os.environ, {"RTL_GAIN": "tuner"}, clear=False):
            self.assertIsNone(audio_uploader.adjust_auto_gain(path))

        self.assertEqual(state.read_auto_gain_state()["gain"], "28")
        self.assertEqual(state.read_auto_gain_state()["clips_since_change"], 3)

    def test_next_clip_uses_persisted_gain(self):
        import audio_uploader
        path = os.path.join(self.tmpdir.name, "clip.wav")
        _write_pcm16(path, [32767] * 16000)
        state.write_auto_gain_state("28", 3)
        with redirect_stdout(io.StringIO()):
            audio_uploader.adjust_auto_gain(path)

        seen, output = self._capture("auto")
        self.assertEqual(len(seen), 1)
        self.assertIn(" -E dc -g 25.4 ", seen[0])
        self.assertNotIn("RTL_GAIN=", output)


class RecordWavGainTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {
            "PI_ATC_STATE_DIR": self.tmpdir.name,
            "CAPTURE_KIND": "sdr",
        }, clear=False)
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def _capture(self, gain):
        seen = []

        def fake_run(cmd, **_kwargs):
            seen.append(cmd)
            return MagicMock(returncode=0, stdout=b"", stderr=b"")

        import audio_uploader

        with patch.dict(os.environ, {"CAPTURE_KIND": "sdr", "RTL_GAIN": gain}, clear=False):
            with patch.object(audio_uploader.subprocess, "run", side_effect=fake_run):
                with patch.object(audio_uploader.os.path, "exists", return_value=True):
                    with patch.object(audio_uploader.os.path, "getsize", return_value=audio_uploader.MIN_WAV_BYTES + 1):
                        with redirect_stdout(io.StringIO()) as buf:
                            audio_uploader.record_wav("/tmp/out.wav", "126.9")

        return seen, buf.getvalue()

    def test_record_wav_auto_uses_persisted_default(self):
        seen, output = self._capture("auto")
        self.assertEqual(len(seen), 1)
        self.assertIn(" -E dc -g 28 ", seen[0])
        self.assertNotIn("RTL_GAIN=", output)

    def test_record_wav_tuner_omits_gain(self):
        seen, output = self._capture("tuner")
        self.assertEqual(len(seen), 1)
        self.assertIn(" -E dc ", seen[0])
        self.assertNotIn(" -g ", seen[0])
        self.assertNotIn("RTL_GAIN=", output)

    def test_record_wav_passes_fixed_gain(self):
        seen, output = self._capture("28")
        self.assertEqual(len(seen), 1)
        self.assertIn(" -E dc -g 28 ", seen[0])
        self.assertNotIn("RTL_GAIN=", output)

    def test_record_wav_invalid_gain_falls_back(self):
        seen, output = self._capture("99")
        self.assertEqual(len(seen), 1)
        self.assertIn(" -E dc -g 28 ", seen[0])
        self.assertIn("RTL_GAIN=99", output)


class GainDocsTest(unittest.TestCase):
    def test_env_template_and_gui_and_readme(self):
        with open(os.path.join(ROOT, "packaging", "env")) as env_file:
            env = env_file.read()

        with open(os.path.join(ROOT, "atis_relay_gui.py")) as gui_file:
            gui = gui_file.read()

        with open(os.path.join(ROOT, "README.md")) as readme_file:
            readme = readme_file.read()

        self.assertIn("RTL_GAIN=auto", env)
        self.assertIn("Tuner gain (USB radio)", gui)
        self.assertIn("Tuner auto", gui)
        self.assertIn("atis-relay set-gain 28", readme)
        self.assertIn("atis-relay set-gain auto", readme)
        self.assertIn("atis-relay set-gain tuner", readme)
        self.assertIn("audio-based automatic gain", readme)
        self.assertNotIn("\u2014", readme)


if __name__ == "__main__":
    unittest.main()
