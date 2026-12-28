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
CODEX_HOOK = REPO_ROOT / "codex" / "runcat-hook.py"


def load_statusline_module():
    spec = importlib.util.spec_from_file_location("claude_statusline", STATUSLINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_codex_hook_module():
    spec = importlib.util.spec_from_file_location("codex_runcat_hook", CODEX_HOOK)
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

    def run_statusline_harness(self, payload, output_path, setup):
        harness = "\n".join(
            (
                "import io",
                "import os",
                "import runpy",
                "import sys",
                "import time",
                textwrap.dedent(setup).strip(),
                f'os.environ["RUNCAT_OUT_FILE"] = {str(output_path)!r}',
                'os.environ["TZ"] = "UTC"',
                'getattr(time, "tzset", lambda: None)()',
                f"sys.stdin = io.StringIO({json.dumps(payload)!r})",
                f"runpy.run_path({str(STATUSLINE)!r}, run_name=\"__main__\")",
            )
        )
        return subprocess.run(
            [sys.executable, "-c", harness],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def assert_fixed_jst_fallback(self, setup):
        payload = {
            "model": {"display_name": "Claude Fallback"},
            "workspace": {"current_dir": "/tmp"},
            "rate_limits": {
                "five_hour": {"used_percentage": 18, "resets_at": 0.5},
            },
        }
        expected_stdout = (
            " Claude Fallback \n"
            " 5h \x1b[38;2;91;200;80m\u2588\u258a\u2591\u2591\u2591\u2591\u2591\u2591\u2591\u2591 18%\x1b[0m "
            "\x1b[2m(01/01 00:00)\x1b[0m "
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "claude.json"
            result = self.run_statusline_harness(payload, output_path, setup)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, expected_stdout)
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                [
                    {"title": "Model", "formattedValue": "Claude Fallback"},
                    {
                        "title": "5h",
                        "formattedValue": "18%",
                        "normalizedValue": 0.18,
                    },
                    {"title": "5h Reset", "formattedValue": "01/01 09:00"},
                ],
            )

    def test_unavailable_zoneinfo_module_uses_fixed_jst_fallback(self):
        self.assert_fixed_jst_fallback(
            """
            import builtins

            real_import = builtins.__import__

            def import_without_zoneinfo(name, *args, **kwargs):
                if name == "zoneinfo":
                    raise ImportError("simulated unavailable zoneinfo")
                return real_import(name, *args, **kwargs)

            builtins.__import__ = import_without_zoneinfo
            """
        )

    def test_unavailable_timezone_data_uses_fixed_jst_fallback(self):
        self.assert_fixed_jst_fallback(
            """
            import types

            fake_zoneinfo = types.ModuleType("zoneinfo")

            class MissingTimezoneData:
                def __init__(self, key):
                    raise RuntimeError(f"simulated missing timezone data: {key}")

            fake_zoneinfo.ZoneInfo = MissingTimezoneData
            sys.modules["zoneinfo"] = fake_zoneinfo
            """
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

    def test_sparse_statusline_input_preserves_existing_usage_snapshot(self):
        full_payload = {
            "model": {"display_name": "Claude Full"},
            "workspace": {"current_dir": "/tmp"},
            "context_window": {"used_percentage": 42.25},
            "rate_limits": {
                "five_hour": {
                    "used_percentage": 18,
                    "resets_at": 1784954409,
                },
                "seven_day": {
                    "used_percentage": 31.5,
                    "resets_at": 1784954409,
                },
            },
        }
        sparse_payload = {
            "model": {"display_name": "Claude Sparse"},
            "workspace": {"current_dir": "/tmp"},
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "claude.json"
            full_result = self.run_statusline(full_payload, output_path)
            self.assertEqual(full_result.returncode, 0, full_result.stderr)
            original_snapshot = output_path.read_text(encoding="utf-8")

            sparse_result = self.run_statusline(sparse_payload, output_path)

            self.assertEqual(sparse_result.returncode, 0, sparse_result.stderr)
            self.assertEqual(sparse_result.stdout, " Claude Sparse ")
            self.assertEqual(
                output_path.read_text(encoding="utf-8"),
                original_snapshot,
                "a model-only update must not erase the last known usage values",
            )

    def test_partial_usage_updates_preserve_missing_metric_groups(self):
        full_payload = {
            "model": {"display_name": "Claude Full"},
            "workspace": {"current_dir": "/tmp"},
            "context_window": {"used_percentage": 42.25},
            "rate_limits": {
                "five_hour": {
                    "used_percentage": 18,
                    "resets_at": 1784954409,
                },
                "seven_day": {
                    "used_percentage": 31.5,
                    "resets_at": 1784954409,
                },
            },
        }
        context_only_payload = {
            "model": {"display_name": "Claude Context"},
            "workspace": {"current_dir": "/tmp"},
            "context_window": {"used_percentage": 55},
        }
        five_hour_only_payload = {
            "model": {"display_name": "Claude 5h"},
            "workspace": {"current_dir": "/tmp"},
            "rate_limits": {
                "five_hour": {"used_percentage": 25},
            },
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "claude.json"
            full_result = self.run_statusline(full_payload, output_path)
            self.assertEqual(full_result.returncode, 0, full_result.stderr)

            context_result = self.run_statusline(context_only_payload, output_path)
            self.assertEqual(context_result.returncode, 0, context_result.stderr)
            context_snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(context_snapshot["metricsBarValue"], "55%")
            self.assertEqual(
                context_snapshot["metrics"],
                [
                    {"title": "Model", "formattedValue": "Claude Context"},
                    {
                        "title": "Context",
                        "formattedValue": "55%",
                        "normalizedValue": 0.55,
                    },
                    {
                        "title": "5h",
                        "formattedValue": "18%",
                        "normalizedValue": 0.18,
                    },
                    {"title": "5h Reset", "formattedValue": "07/25 13:40"},
                    {
                        "title": "7d",
                        "formattedValue": "31.5%",
                        "normalizedValue": 0.315,
                    },
                    {"title": "7d Reset", "formattedValue": "07/25 13:40"},
                ],
            )

            full_result = self.run_statusline(full_payload, output_path)
            self.assertEqual(full_result.returncode, 0, full_result.stderr)

            five_hour_result = self.run_statusline(five_hour_only_payload, output_path)
            self.assertEqual(five_hour_result.returncode, 0, five_hour_result.stderr)
            five_hour_snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(five_hour_snapshot["metricsBarValue"], "42.25%")
            self.assertEqual(
                five_hour_snapshot["metrics"],
                [
                    {"title": "Model", "formattedValue": "Claude 5h"},
                    {
                        "title": "Context",
                        "formattedValue": "42.25%",
                        "normalizedValue": 0.4225,
                    },
                    {
                        "title": "5h",
                        "formattedValue": "25%",
                        "normalizedValue": 0.25,
                    },
                    {
                        "title": "7d",
                        "formattedValue": "31.5%",
                        "normalizedValue": 0.315,
                    },
                    {"title": "7d Reset", "formattedValue": "07/25 13:40"},
                ],
            )

    def test_partial_usage_update_overwrites_corrupt_existing_snapshot(self):
        payload = {
            "model": {"display_name": "Claude Context"},
            "workspace": {"current_dir": "/tmp"},
            "context_window": {"used_percentage": 55},
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "claude.json"
            output_path.write_text("{", encoding="utf-8")

            result = self.run_statusline(payload, output_path)

            self.assertEqual(result.returncode, 0, result.stderr)
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["metricsBarValue"], "55%")
            self.assertEqual(
                snapshot["metrics"],
                [
                    {"title": "Model", "formattedValue": "Claude Context"},
                    {
                        "title": "Context",
                        "formattedValue": "55%",
                        "normalizedValue": 0.55,
                    },
                ],
            )

    def test_reset_metrics_use_jst_without_changing_terminal_utc_suffixes(self):
        payload = {
            "model": {"display_name": "Claude Test"},
            "workspace": {"current_dir": "/tmp"},
            "context_window": {"used_percentage": 42.25},
            "rate_limits": {
                "five_hour": {"used_percentage": 18, "resets_at": 0.5},
                "seven_day": {"used_percentage": 31.5, "resets_at": 1.5},
            },
        }
        expected_stdout = (
            " Claude Test \n"
            " ctx \x1b[38;2;215;200;80m\u2588\u2588\u2588\u2588\u258f\u2591\u2591\u2591\u2591\u2591 42%\x1b[0m \n"
            " 5h \x1b[38;2;91;200;80m\u2588\u258a\u2591\u2591\u2591\u2591\u2591\u2591\u2591\u2591 18%\x1b[0m "
            "\x1b[2m(01/01 00:00)\x1b[0m \n"
            " 7d \x1b[38;2;160;200;80m\u2588\u2588\u2588\u258f\u2591\u2591\u2591\u2591\u2591\u2591 32%\x1b[0m "
            "\x1b[2m(01/01 00:00)\x1b[0m "
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "claude.json"
            result = self.run_statusline(
                payload,
                output_path,
                env_overrides={"TZ": "UTC"},
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, expected_stdout)
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))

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
                {"title": "5h Reset", "formattedValue": "01/01 09:00"},
                {
                    "title": "7d",
                    "formattedValue": "31.5%",
                    "normalizedValue": 0.315,
                },
                {"title": "7d Reset", "formattedValue": "01/01 09:00"},
            ],
        )

    def test_reset_metric_formats_known_epoch_in_jst(self):
        payload = {
            "model": {"display_name": "Claude Test"},
            "workspace": {"current_dir": "/tmp"},
            "rate_limits": {
                "five_hour": {
                    "used_percentage": 18,
                    "resets_at": 1784954409,
                },
            },
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "claude.json"
            result = self.run_statusline(
                payload,
                output_path,
                env_overrides={"TZ": "UTC"},
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(
            snapshot["metrics"][2],
            {"title": "5h Reset", "formattedValue": "07/25 13:40"},
        )

    def test_invalid_reset_values_and_orphaned_resets_are_omitted(self):
        statusline = load_statusline_module()
        invalid_resets = [
            True,
            "1784954409",
            -1,
            math.nan,
            math.inf,
            1e300,
            10**1000,
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            for invalid_reset in invalid_resets:
                with self.subTest(reset=invalid_reset):
                    snapshot = statusline.build_runcat_snapshot(
                        "Claude Test",
                        None,
                        18,
                        None,
                        five_hour_reset=invalid_reset,
                    )
                    self.assertEqual(
                        snapshot["metrics"],
                        [
                            {"title": "Model", "formattedValue": "Claude Test"},
                            {
                                "title": "5h",
                                "formattedValue": "18%",
                                "normalizedValue": 0.18,
                            },
                        ],
                    )

            orphaned_payload = {
                "model": {"display_name": "Claude Test"},
                "workspace": {"current_dir": "/tmp"},
                "rate_limits": {
                    "five_hour": {
                        "used_percentage": True,
                        "resets_at": 1784954409,
                    },
                    "seven_day": {
                        "used_percentage": "31.5",
                        "resets_at": 1784954409,
                    },
                },
            }
            orphaned_path = Path(temp_dir) / "orphaned.json"
            orphaned_result = self.run_statusline(orphaned_payload, orphaned_path)

            self.assertEqual(orphaned_result.returncode, 0, orphaned_result.stderr)
            self.assertEqual(
                json.loads(orphaned_path.read_text(encoding="utf-8"))["metrics"],
                [{"title": "Model", "formattedValue": "Claude Test"}],
            )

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


class CodexRunCatMetricsTests(unittest.TestCase):
    maxDiff = None

    def run_hook(self, payload, output_path=None, env_overrides=None):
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
            [sys.executable, str(CODEX_HOOK)],
            input=input_text,
            capture_output=True,
            text=True,
            env=env,
            cwd="/tmp",
            timeout=10,
            check=False,
        )

    def run_hook_harness(self, payload, output_path, setup):
        harness = "\n".join(
            (
                "import io",
                "import os",
                "import runpy",
                "import sys",
                "import time",
                textwrap.dedent(setup).strip(),
                f'os.environ["RUNCAT_OUT_FILE"] = {str(output_path)!r}',
                'os.environ["TZ"] = "UTC"',
                'getattr(time, "tzset", lambda: None)()',
                f"sys.stdin = io.StringIO({json.dumps(payload)!r})",
                f"runpy.run_path({str(CODEX_HOOK)!r}, run_name=\"__main__\")",
            )
        )
        return subprocess.run(
            [sys.executable, "-c", harness],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    @staticmethod
    def token_count_event(
        total_tokens,
        context_window,
        primary,
        secondary,
        last_total_tokens=None,
    ):
        if last_total_tokens is None:
            last_total_tokens = total_tokens
        return {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {"total_tokens": total_tokens},
                    "last_token_usage": {"total_tokens": last_total_tokens},
                    "model_context_window": context_window,
                },
                "rate_limits": {
                    "primary": primary,
                    "secondary": secondary,
                },
            },
        }

    def assert_codex_fixed_jst_fallback(self, setup):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            transcript_path.write_text(
                json.dumps(
                    self.token_count_event(
                        True,
                        100,
                        {
                            "window_minutes": 300,
                            "used_percent": 18,
                            "resets_at": 0.5,
                        },
                        None,
                    )
                ),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook_harness(
                {
                    "transcript_path": str(transcript_path),
                    "model": "gpt-fallback",
                },
                output_path,
                setup,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                [
                    {"title": "Model", "formattedValue": "gpt-fallback"},
                    {
                        "title": "5h",
                        "formattedValue": "18%",
                        "normalizedValue": 0.18,
                    },
                    {"title": "5h Reset", "formattedValue": "01/01 09:00"},
                ],
            )

    def test_codex_unavailable_zoneinfo_module_uses_fixed_jst_fallback(self):
        self.assert_codex_fixed_jst_fallback(
            """
            import builtins

            real_import = builtins.__import__

            def import_without_zoneinfo(name, *args, **kwargs):
                if name == "zoneinfo":
                    raise ImportError("simulated unavailable zoneinfo")
                return real_import(name, *args, **kwargs)

            builtins.__import__ = import_without_zoneinfo
            """
        )

    def test_codex_unavailable_timezone_data_uses_fixed_jst_fallback(self):
        self.assert_codex_fixed_jst_fallback(
            """
            import types

            fake_zoneinfo = types.ModuleType("zoneinfo")

            class MissingTimezoneData:
                def __init__(self, key):
                    raise RuntimeError(f"simulated missing timezone data: {key}")

            fake_zoneinfo.ZoneInfo = MissingTimezoneData
            sys.modules["zoneinfo"] = fake_zoneinfo
            """
        )

    def test_rate_limit_resets_use_explicit_jst_and_accept_fractional_epochs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            transcript_path.write_text(
                json.dumps(
                    self.token_count_event(
                        True,
                        100,
                        {
                            "window_minutes": 300,
                            "used_percent": 12.5,
                            "resets_at": 1784954409,
                        },
                        {
                            "window_minutes": 10080,
                            "used_percent": 40,
                            "resets_at": 0.5,
                        },
                    )
                ),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
                env_overrides={"TZ": "UTC"},
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertNotIn("metricsBarValue", snapshot)
            self.assertEqual(
                snapshot["metrics"],
                [
                    {"title": "Model", "formattedValue": "gpt-test"},
                    {
                        "title": "5h",
                        "formattedValue": "12.5%",
                        "normalizedValue": 0.125,
                    },
                    {"title": "5h Reset", "formattedValue": "07/25 13:40"},
                    {
                        "title": "7d",
                        "formattedValue": "40%",
                        "normalizedValue": 0.4,
                    },
                    {"title": "7d Reset", "formattedValue": "01/01 09:00"},
                ],
            )

    def test_invalid_rate_limit_resets_are_omitted(self):
        invalid_resets = (
            True,
            "1784954409",
            -1,
            math.nan,
            math.inf,
            sys.float_info.max,
            10**1000,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            for index, resets_at in enumerate(invalid_resets):
                with self.subTest(resets_at=resets_at):
                    transcript_path = Path(temp_dir) / f"invalid-reset-{index}.jsonl"
                    transcript_path.write_text(
                        json.dumps(
                            self.token_count_event(
                                True,
                                100,
                                {
                                    "window_minutes": 300,
                                    "used_percent": 18,
                                    "resets_at": resets_at,
                                },
                                None,
                            )
                        ),
                        encoding="utf-8",
                    )
                    output_path = Path(temp_dir) / f"invalid-reset-{index}.json"

                    result = self.run_hook(
                        {
                            "transcript_path": str(transcript_path),
                            "model": "gpt-test",
                        },
                        output_path,
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "{}\n")
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(
                        json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                        [
                            {"title": "Model", "formattedValue": "gpt-test"},
                            {
                                "title": "5h",
                                "formattedValue": "18%",
                                "normalizedValue": 0.18,
                            },
                        ],
                    )

    def test_valid_reset_is_not_emitted_for_invalid_percentage(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            transcript_path.write_text(
                json.dumps(
                    self.token_count_event(
                        True,
                        100,
                        {
                            "window_minutes": 300,
                            "used_percent": "18",
                            "resets_at": 1784954409,
                        },
                        None,
                    )
                ),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                [{"title": "Model", "formattedValue": "gpt-test"}],
            )

    def test_duplicate_title_keeps_primary_percentage_even_if_reset_is_invalid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            transcript_path.write_text(
                json.dumps(
                    self.token_count_event(
                        True,
                        100,
                        {
                            "window_minutes": 90,
                            "used_percent": 25,
                            "resets_at": "invalid",
                        },
                        {
                            "window_minutes": 90,
                            "used_percent": 75,
                            "resets_at": 1784954409,
                        },
                    )
                ),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                [
                    {"title": "Model", "formattedValue": "gpt-test"},
                    {
                        "title": "90m",
                        "formattedValue": "25%",
                        "normalizedValue": 0.25,
                    },
                ],
            )

    def test_duplicate_title_uses_secondary_pair_if_primary_percentage_is_invalid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            transcript_path.write_text(
                json.dumps(
                    self.token_count_event(
                        True,
                        100,
                        {
                            "window_minutes": 90,
                            "used_percent": "25",
                            "resets_at": 0.5,
                        },
                        {
                            "window_minutes": 90,
                            "used_percent": 75,
                            "resets_at": 1784954409,
                        },
                    )
                ),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                [
                    {"title": "Model", "formattedValue": "gpt-test"},
                    {
                        "title": "90m",
                        "formattedValue": "75%",
                        "normalizedValue": 0.75,
                    },
                    {"title": "90m Reset", "formattedValue": "07/25 13:40"},
                ],
            )

    def test_complete_snapshot_uses_latest_token_count_event(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            old_event = self.token_count_event(
                128000,
                256000,
                {"window_minutes": 300, "used_percent": 5},
                {"window_minutes": 10080, "used_percent": 20},
            )
            latest_event = self.token_count_event(
                64000,
                256000,
                {"window_minutes": 300, "used_percent": 12.5},
                {"window_minutes": 10080, "used_percent": 40},
            )
            transcript_path.write_text(
                "\n".join((json.dumps(old_event), json.dumps(latest_event))),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(snapshot["title"], "Codex")
        self.assertEqual(snapshot["symbol"], "camera.aperture")
        self.assertEqual(snapshot["metricsBarValue"], "25%")
        self.assertEqual(
            snapshot["metrics"],
            [
                {"title": "Model", "formattedValue": "gpt-test"},
                {
                    "title": "Context",
                    "formattedValue": "25%",
                    "normalizedValue": 0.25,
                },
                {
                    "title": "5h",
                    "formattedValue": "12.5%",
                    "normalizedValue": 0.125,
                },
                {
                    "title": "7d",
                    "formattedValue": "40%",
                    "normalizedValue": 0.4,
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

    def test_context_uses_last_token_usage_instead_of_accumulated_total(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            transcript_path.write_text(
                json.dumps(
                    self.token_count_event(
                        192000,
                        256000,
                        None,
                        None,
                        last_total_tokens=64000,
                    )
                ),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertIn("metricsBarValue", snapshot)
            self.assertEqual(snapshot["metricsBarValue"], "25%")
            self.assertEqual(
                snapshot["metrics"][1],
                {
                    "title": "Context",
                    "formattedValue": "25%",
                    "normalizedValue": 0.25,
                },
            )

    def test_transcript_ignores_bad_lines_and_deduplicates_window_titles(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            first_event = self.token_count_event(
                10,
                100,
                {"window_minutes": 60, "used_percent": 10},
                {"window_minutes": 120, "used_percent": 20},
            )
            latest_event = self.token_count_event(
                20,
                100,
                {"window_minutes": 90, "used_percent": 25},
                {"window_minutes": 90, "used_percent": 75},
            )
            lines = [
                "{",
                json.dumps(first_event),
                "[]",
                json.dumps({"type": "event_msg", "payload": []}),
                json.dumps(latest_event),
                "null",
            ]
            transcript_path.write_text("\n".join(lines), encoding="utf-8")
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "  gpt-test  "},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(
                snapshot["metrics"],
                [
                    {"title": "Model", "formattedValue": "gpt-test"},
                    {
                        "title": "Context",
                        "formattedValue": "20%",
                        "normalizedValue": 0.2,
                    },
                    {
                        "title": "90m",
                        "formattedValue": "25%",
                        "normalizedValue": 0.25,
                    },
                ],
            )

    def test_transcript_preserves_latest_event_before_invalid_utf8_line(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "rollout.jsonl"
            valid_event = self.token_count_event(64000, 256000, None, None)
            transcript_path.write_bytes(
                json.dumps(valid_event).encode("utf-8") + b"\n\xff\xfe\n"
            )
            output_path = Path(temp_dir) / "codex.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertIn("metricsBarValue", snapshot)
            self.assertEqual(snapshot["metricsBarValue"], "25%")
            self.assertEqual(
                snapshot["metrics"],
                [
                    {"title": "Model", "formattedValue": "gpt-test"},
                    {
                        "title": "Context",
                        "formattedValue": "25%",
                        "normalizedValue": 0.25,
                    },
                ],
            )

    def test_missing_transcript_writes_model_only_without_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "codex.json"
            result = self.run_hook(
                {
                    "transcript_path": str(Path(temp_dir) / "missing.jsonl"),
                    "model": "  gpt-missing  ",
                },
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(
                snapshot["metrics"],
                [{"title": "Model", "formattedValue": "gpt-missing"}],
            )
            self.assertNotIn("metricsBarValue", snapshot)

    def test_invalid_numbers_are_omitted_and_valid_percentages_are_clamped(self):
        invalid_cases = [
            (
                True,
                256000,
                {"window_minutes": 300, "used_percent": True},
                {"window_minutes": 10080, "used_percent": math.nan},
            ),
            (
                math.inf,
                -1,
                {"window_minutes": 300, "used_percent": math.inf},
                {"window_minutes": 10080, "used_percent": -math.inf},
            ),
        ]
        invalid_windows = [True, math.nan, math.inf, -1, 0]

        with tempfile.TemporaryDirectory() as temp_dir:
            for index, (total, window, primary, secondary) in enumerate(invalid_cases):
                with self.subTest(kind="invalid percentages", index=index):
                    transcript_path = Path(temp_dir) / f"invalid-{index}.jsonl"
                    transcript_path.write_text(
                        json.dumps(
                            self.token_count_event(total, window, primary, secondary)
                        ),
                        encoding="utf-8",
                    )
                    output_path = Path(temp_dir) / f"invalid-{index}.json"
                    result = self.run_hook(
                        {"transcript_path": str(transcript_path), "model": "gpt-test"},
                        output_path,
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "{}\n")
                    self.assertEqual(result.stderr, "")
                    output_text = output_path.read_text(encoding="utf-8")
                    self.assertNotIn("NaN", output_text)
                    self.assertNotIn("Infinity", output_text)
                    self.assertEqual(
                        json.loads(output_text)["metrics"],
                        [{"title": "Model", "formattedValue": "gpt-test"}],
                    )

            for index, invalid_window in enumerate(invalid_windows):
                with self.subTest(kind="invalid rate window", value=invalid_window):
                    transcript_path = Path(temp_dir) / f"window-{index}.jsonl"
                    transcript_path.write_text(
                        json.dumps(
                            self.token_count_event(
                                True,
                                100,
                                {"window_minutes": invalid_window, "used_percent": 25},
                                None,
                            )
                        ),
                        encoding="utf-8",
                    )
                    output_path = Path(temp_dir) / f"window-{index}.json"
                    result = self.run_hook(
                        {"transcript_path": str(transcript_path), "model": "gpt-test"},
                        output_path,
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "{}\n")
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(
                        json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                        [{"title": "Model", "formattedValue": "gpt-test"}],
                    )

            clamped_transcript = Path(temp_dir) / "clamped.jsonl"
            clamped_transcript.write_text(
                json.dumps(
                    self.token_count_event(
                        150,
                        100,
                        {"window_minutes": 90, "used_percent": -5},
                        {"window_minutes": 120, "used_percent": 140},
                    )
                ),
                encoding="utf-8",
            )
            clamped_output = Path(temp_dir) / "clamped.json"
            clamped_result = self.run_hook(
                {"transcript_path": str(clamped_transcript), "model": "gpt-test"},
                clamped_output,
            )

            self.assertEqual(clamped_result.returncode, 0, clamped_result.stderr)
            self.assertEqual(clamped_result.stdout, "{}\n")
            self.assertEqual(clamped_result.stderr, "")
            clamped_snapshot = json.loads(clamped_output.read_text(encoding="utf-8"))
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
                        "title": "90m",
                        "formattedValue": "0%",
                        "normalizedValue": 0.0,
                    },
                    {
                        "title": "2h",
                        "formattedValue": "100%",
                        "normalizedValue": 1.0,
                    },
                ],
            )

    def test_non_number_numeric_fields_are_omitted_without_failure(self):
        invalid_cases = (
            self.token_count_event(
                "64000",
                256000,
                {"window_minutes": 300, "used_percent": "12.5"},
                {"window_minutes": {"minutes": 10080}, "used_percent": 40},
            ),
            self.token_count_event(
                64000,
                {"tokens": 256000},
                {"window_minutes": "300", "used_percent": 12.5},
                {"window_minutes": 10080, "used_percent": {"percent": 40}},
            ),
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            for index, event in enumerate(invalid_cases):
                with self.subTest(index=index):
                    transcript_path = Path(temp_dir) / f"non-number-{index}.jsonl"
                    transcript_path.write_text(json.dumps(event), encoding="utf-8")
                    output_path = Path(temp_dir) / f"non-number-{index}.json"

                    result = self.run_hook(
                        {"transcript_path": str(transcript_path), "model": "gpt-test"},
                        output_path,
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "{}\n")
                    self.assertEqual(result.stderr, "")
                    output_text = output_path.read_text(encoding="utf-8")
                    self.assertNotIn("NaN", output_text)
                    self.assertNotIn("Infinity", output_text)
                    snapshot = json.loads(output_text)
                    self.assertEqual(snapshot["title"], "Codex")
                    self.assertEqual(snapshot["symbol"], "camera.aperture")
                    self.assertEqual(
                        snapshot["metrics"],
                        [{"title": "Model", "formattedValue": "gpt-test"}],
                    )
                    self.assertNotIn("metricsBarValue", snapshot)
                    parsed_timestamp = datetime.fromisoformat(
                        snapshot["lastUpdatedDate"].replace("Z", "+00:00")
                    )
                    self.assertIsNotNone(parsed_timestamp.tzinfo)

    def test_high_precision_context_uses_g_format_and_rounds_normalized_value(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transcript_path = Path(temp_dir) / "high-precision.jsonl"
            transcript_path.write_text(
                json.dumps(self.token_count_event(1, 3, None, None)),
                encoding="utf-8",
            )
            output_path = Path(temp_dir) / "high-precision.json"

            result = self.run_hook(
                {"transcript_path": str(transcript_path), "model": "gpt-test"},
                output_path,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            snapshot = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["metricsBarValue"], "33.3333%")
            self.assertEqual(
                snapshot["metrics"],
                [
                    {"title": "Model", "formattedValue": "gpt-test"},
                    {
                        "title": "Context",
                        "formattedValue": "33.3333%",
                        "normalizedValue": 0.3333,
                    },
                ],
            )

    def test_malformed_and_non_object_hook_input_use_codex_model(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            hook_inputs = (
                "{",
                "[]",
                json.dumps({"model": "   "}),
                json.dumps({"model": 7}),
            )
            for index, hook_input in enumerate(hook_inputs):
                with self.subTest(hook_input=hook_input):
                    output_path = Path(temp_dir) / f"hook-{index}.json"
                    result = self.run_hook(hook_input, output_path)

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "{}\n")
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(
                        json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                        [{"title": "Model", "formattedValue": "Codex"}],
                    )

    def test_output_failure_reports_diagnostic_exits_zero_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            parent = Path(temp_dir) / "existing"
            parent.mkdir()
            output_path = parent / "snapshot.json"
            output_path.write_text("old snapshot", encoding="utf-8")
            harness = textwrap.dedent(
                f"""
                import io
                import os
                import runpy

                def failing_replace(source, destination):
                    raise OSError("replace failed")

                os.replace = failing_replace
                os.environ["RUNCAT_OUT_FILE"] = {str(output_path)!r}
                sys_input = {{"model": "gpt-test"}}
                import json
                import sys
                sys.stdin = io.StringIO(json.dumps(sys_input))
                runpy.run_path({str(CODEX_HOOK)!r}, run_name="__main__")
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
            self.assertEqual(result.stdout, "{}\n")
            self.assertTrue(result.stderr.startswith("RunCat Codex hook:"), result.stderr)
            self.assertEqual(output_path.read_text(encoding="utf-8"), "old snapshot")
            self.assertEqual(list(parent.glob(".runcat-*")), [])

    def test_default_output_path_uses_home_codex_directory(self):
        with tempfile.TemporaryDirectory() as temp_home:
            result = self.run_hook(
                {"model": "gpt-test"},
                env_overrides={"HOME": temp_home},
            )
            output_path = Path(temp_home) / ".codex" / "runcat-usage.json"

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "{}\n")
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8"))["metrics"],
                [{"title": "Model", "formattedValue": "gpt-test"}],
            )

    def test_atomic_writer_strictly_rejects_nan_without_leakage(self):
        codex_hook = load_codex_hook_module()
        self.assertTrue(
            hasattr(codex_hook, "atomic_write_json"),
            "importable atomic_write_json helper is missing",
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "snapshot.json"

            with self.assertRaises(ValueError):
                codex_hook.atomic_write_json(
                    str(output_path),
                    {"normalizedValue": math.nan},
                )

            self.assertFalse(output_path.exists())
            self.assertEqual(list(Path(temp_dir).glob(".runcat-*")), [])


if __name__ == "__main__":
    unittest.main()
