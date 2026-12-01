#!/usr/bin/env python3
import io
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

import atis_relay_ctl as ctl
import atis_relay_devices as devices
import pi_atc_cli
import pi_atc_config as config


TOKEN = "desktop-secret-station-token"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class ParseRtlGainTest(unittest.TestCase):
    def test_auto_and_blank_are_auto(self):
        self.assertEqual(devices.parse_rtl_gain(None), "auto")
        self.assertEqual(devices.parse_rtl_gain(""), "auto")
        self.assertEqual(devices.parse_rtl_gain("  "), "auto")
        self.assertEqual(devices.parse_rtl_gain("auto"), "auto")
        self.assertEqual(devices.parse_rtl_gain("Auto"), "auto")
        self.assertEqual(devices.parse_rtl_gain(" AUTO "), "auto")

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
    def test_auto_adds_dc_and_omits_gain(self):
        with patch.object(devices, "rtl_fm_path", return_value="rtl_fm"):
            args = devices.rtl_fm_argv(126.9, 16000, "auto")

        self.assertEqual(args, [
            "rtl_fm", "-f", "126.9M", "-M", "am", "-E", "dc",
            "-s", "24000", "-r", "16000", "-",
        ])
        self.assertNotIn("-g", args)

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

        self.assertNotIn("-g", args)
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


class RecordWavGainTest(unittest.TestCase):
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

    def test_record_wav_omits_gain_for_auto(self):
        seen, output = self._capture("auto")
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
        self.assertIn(" -E dc ", seen[0])
        self.assertNotIn(" -g ", seen[0])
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
        self.assertIn("atis-relay set-gain 28", readme)
        self.assertIn("atis-relay set-gain auto", readme)
        self.assertIn("Start around 20 to 30 dB", readme)
        self.assertNotIn("\u2014", readme)


if __name__ == "__main__":
    unittest.main()
