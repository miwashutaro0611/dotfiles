import importlib.util
from datetime import datetime
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
STATUSLINE = REPO_ROOT / "claude" / "statusline.py"


def load_statusline_module():
    spec = importlib.util.spec_from_file_location("claude_statusline", STATUSLINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RunCatMetricsTests(unittest.TestCase):
    maxDiff = None

    def run_statusline(self, payload, output_path=None, env_overrides=None):
        if isinstance(payload, str):
            input_text = payload
        else:
            input_text = json.dumps(payload)
        env = os.environ.copy()
        if output_path is None:
            env.pop("RUNCAT_OUT_FILE", None)
        else:
            env["RUNCAT_OUT_FILE"] = str(output_path)
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [sys.executable, str(STATUSLINE)],
            input=input_text,
            capture_output=True,
            text=True,
            env=env,
            cwd="/tmp",
            timeout=10,
            check=False,
        )

    def test_official_snapshot_and_exact_statusline_stdout(self):
        payload = {
            "model": {"display_name": "Claude Test"},
            "workspace": {"current_dir": "/tmp"},
            "context_window": {"used_percentage": 42.25},
            "rate_limits": {
                "five_hour": {"used_percentage": 18},
                "seven_day": {"used_percentage": 31.5},
            },
        }
        expected_stdout = (
            " Claude Test \n"
            " ctx \x1b[38;2;215;200;80m████▏░░░░░ 42%\x1b[0m \n"
            " 5h \x1b[38;2;91;200;80m█▊░░░░░░░░ 18%\x1b[0m \n"
            " 7d \x1b[38;2;160;200;80m███▏░░░░░░ 32%\x1b[0m "
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "claude.json"
            result = self.run_statusline(payload, output_path)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, expected_stdout)
            self.assertTrue(output_path.exists(), "RunCat snapshot was not written")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(snapshot["title"], "Claude Code")
        self.assertEqual(snapshot["symbol"], "staroflife")
        self.assertEqual(snapshot["metricsBarValue"], "42.25%")
        self.assertEqual(
            snapshot["metrics"],
            [
                {"title": "Model", "formattedValue": "Claude Test"},
                {
                    "title": "Context",
                    "formattedValue": "42.25%",
                    "normalizedValue": 0.4225,
                },
                {
                    "title": "5h",
                    "formattedValue": "18%",
                    "normalizedValue": 0.18,
                },
                {
                    "title": "7d",
                    "formattedValue": "31.5%",
                    "normalizedValue": 0.315,
                },
            ],
        )
        self.assertRegex(
            snapshot["lastUpdatedDate"],
            r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$",
        )
        parsed_timestamp = datetime.fromisoformat(
            snapshot["lastUpdatedDate"].replace("Z", "+00:00")
        )
        self.assertIsNotNone(parsed_timestamp.tzinfo)

    def test_snapshot_preserves_precision_and_rounds_normalized_value(self):
        statusline = load_statusline_module()

        snapshot = statusline.build_runcat_snapshot(
            "Claude Test",
            33.33333,
            None,
            None,
        )

        self.assertEqual(snapshot["metricsBarValue"], "33.3333%")
        self.assertEqual(
            snapshot["metrics"][1],
            {
                "title": "Context",
                "formattedValue": "33.3333%",
                "normalizedValue": 0.3333,
            },
        )

    def test_atomic_write_uses_same_directory_marker_and_replace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "snapshot.json"
            output_path.write_text("old snapshot", encoding="utf-8")
            harness = textwrap.dedent(
                f"""
                import io
                import os
                import runpy
                import sys
                import tempfile

                output = {str(output_path)!r}
                calls = []
                real_mkstemp = tempfile.mkstemp
                real_replace = os.replace

                def traced_mkstemp(*args, **kwargs):
                    result = real_mkstemp(*args, **kwargs)
                    calls.append(("mkstemp", args, kwargs, result[1]))
                    return result

                def traced_replace(source, destination):
                    calls.append(("replace", source, destination))
                    return real_replace(source, destination)

                tempfile.mkstemp = traced_mkstemp
                os.replace = traced_replace
                os.environ["RUNCAT_OUT_FILE"] = output
                sys.stdin = io.StringIO('{{"workspace": {{"current_dir": "/tmp"}}}}')
                runpy.run_path({str(STATUSLINE)!r}, run_name="__main__")

                mkstemp_call = next(call for call in calls if call[0] == "mkstemp")
                replace_call = next(call for call in calls if call[0] == "replace")
                assert mkstemp_call[2]["dir"] == os.path.dirname(output), calls
                assert mkstemp_call[2]["prefix"] == ".runcat-", calls
                assert os.path.dirname(replace_call[1]) == os.path.dirname(output), calls
                assert replace_call[2] == output, calls
                """
            )
            result = subprocess.run(
                [sys.executable, "-c", harness],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                list(Path(temp_dir).glob(".runcat-*")),
                [],
                "atomic temp marker was not cleaned up",
            )
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["title"],
                "Claude Code",
            )

    def test_malformed_non_object_and_nested_non_objects_are_safe(self):
        cases = {
            "malformed": "{",
            "top-level array": "[]",
            "nested non-objects": {
                "model": 1,
                "workspace": "nowhere",
                "context_window": [],
                "rate_limits": {"five_hour": None, "seven_day": "invalid"},
            },
            "empty model": {
                "model": {"display_name": ""},
                "workspace": {"current_dir": "/tmp"},
            },
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            for index, (name, payload) in enumerate(cases.items()):
                with self.subTest(name=name):
                    output_path = Path(temp_dir) / f"{index}.json"
                    result = self.run_statusline(payload, output_path)

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, " Claude ")
                    snapshot = json.loads(output_path.read_text(encoding="utf-8"))
                    self.assertEqual(
                        snapshot["metrics"],
                        [{"title": "Model", "formattedValue": "Claude Code"}],
                    )
                    self.assertNotIn("metricsBarValue", snapshot)

    def test_percentage_validation_clamping_and_nan_exit_zero(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            invalid_payload = {
                "model": {"display_name": "Claude Test"},
                "workspace": {"current_dir": "/tmp"},
                "context_window": {"used_percentage": math.nan},
                "rate_limits": {
                    "five_hour": {"used_percentage": True},
                    "seven_day": {"used_percentage": "31"},
                },
            }
            invalid_path = Path(temp_dir) / "invalid.json"
            invalid_result = self.run_statusline(invalid_payload, invalid_path)

            self.assertEqual(invalid_result.returncode, 0, invalid_result.stderr)
            self.assertEqual(invalid_result.stdout, " Claude Test ")
            invalid_text = invalid_path.read_text(encoding="utf-8")
            self.assertNotIn("NaN", invalid_text)
            self.assertEqual(
                json.loads(invalid_text)["metrics"],
                [{"title": "Model", "formattedValue": "Claude Test"}],
            )

            infinity_payload = {
                "model": {"display_name": "Claude Test"},
                "workspace": {"current_dir": "/tmp"},
                "context_window": {"used_percentage": math.inf},
                "rate_limits": {
                    "five_hour": {"used_percentage": -math.inf},
                },
            }
            infinity_path = Path(temp_dir) / "infinity.json"
            infinity_result = self.run_statusline(infinity_payload, infinity_path)

            self.assertEqual(infinity_result.returncode, 0, infinity_result.stderr)
            self.assertEqual(infinity_result.stdout, " Claude Test ")
            infinity_text = infinity_path.read_text(encoding="utf-8")
            self.assertNotIn("Infinity", infinity_text)
            self.assertEqual(
                json.loads(infinity_text)["metrics"],
                [{"title": "Model", "formattedValue": "Claude Test"}],
            )

            clamped_payload = {
                "model": {"display_name": "Claude Test"},
                "workspace": {"current_dir": "/tmp"},
                "context_window": {"used_percentage": 120},
                "rate_limits": {
                    "five_hour": {"used_percentage": -5},
                    "seven_day": {"used_percentage": 31.5},
                },
            }
            clamped_path = Path(temp_dir) / "clamped.json"
            clamped_result = self.run_statusline(clamped_payload, clamped_path)

            self.assertEqual(clamped_result.returncode, 0, clamped_result.stderr)
            self.assertIn("ctx \x1b[38;2;255;0;60m██████████ 100%", clamped_result.stdout)
            self.assertIn("5h \x1b[38;2;0;200;80m ░░░░░░░░░ 0%", clamped_result.stdout)
            clamped_snapshot = json.loads(clamped_path.read_text(encoding="utf-8"))
            self.assertEqual(clamped_snapshot["metricsBarValue"], "100%")
            self.assertEqual(
                clamped_snapshot["metrics"][1:],
                [
                    {
                        "title": "Context",
                        "formattedValue": "100%",
                        "normalizedValue": 1.0,
                    },
                    {
                        "title": "5h",
                        "formattedValue": "0%",
                        "normalizedValue": 0.0,
                    },
                    {
                        "title": "7d",
                        "formattedValue": "31.5%",
                        "normalizedValue": 0.315,
                    },
                ],
            )

    def test_output_failure_isolated_and_atomic_temp_cleaned(self):
        payload = {
            "model": {"display_name": "Claude Test"},
            "workspace": {"current_dir": "/tmp"},
            "context_window": {"used_percentage": 42.25},
        }
        expected_stdout = (
            " Claude Test \n"
            " ctx \x1b[38;2;215;200;80m████▏░░░░░ 42%\x1b[0m "
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            parent = Path(temp_dir) / "existing" / "nested"
            parent.mkdir(parents=True)
            failing_target = parent / "target-is-a-directory"
            failing_target.mkdir()
            harness = textwrap.dedent(
                f"""
                import io
                import json
                import os
                import runpy
                import sys
                import tempfile

                calls = []
                real_mkstemp = tempfile.mkstemp

                def traced_mkstemp(*args, **kwargs):
                    result = real_mkstemp(*args, **kwargs)
                    calls.append(result[1])
                    return result

                tempfile.mkstemp = traced_mkstemp
                os.environ["RUNCAT_OUT_FILE"] = {str(failing_target)!r}
                sys.stdin = io.StringIO({json.dumps(payload)!r})
                runpy.run_path({str(STATUSLINE)!r}, run_name="__main__")
                assert calls, "snapshot writer did not attempt an atomic temp file"
                """
            )
            result = subprocess.run(
                [sys.executable, "-c", harness],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected_stdout)
            self.assertEqual(list(parent.glob(".runcat-*")), [])

    def test_default_output_path_uses_home_claude_directory(self):
        payload = {
            "model": {"display_name": "Claude Test"},
            "workspace": {"current_dir": "/tmp"},
        }

        with tempfile.TemporaryDirectory() as temp_home:
            result = self.run_statusline(
                payload,
                env_overrides={"HOME": temp_home},
            )
            output_path = Path(temp_home) / ".claude" / "runcat-usage.json"

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, " Claude Test ")
            self.assertTrue(output_path.exists(), "default snapshot was not written")
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                [{"title": "Model", "formattedValue": "Claude Test"}],
            )

    def test_atomic_writer_rejects_nan_without_target_or_temp_leakage(self):
        statusline = load_statusline_module()
        self.assertTrue(
            hasattr(statusline, "atomic_write_json"),
            "importable atomic_write_json helper is missing",
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "snapshot.json"

            with self.assertRaises(ValueError):
                statusline.atomic_write_json(
                    str(output_path),
                    {"normalizedValue": math.nan},
                )

            self.assertFalse(output_path.exists())
            self.assertEqual(list(Path(temp_dir).glob(".runcat-*")), [])


if __name__ == "__main__":
    unittest.main()
