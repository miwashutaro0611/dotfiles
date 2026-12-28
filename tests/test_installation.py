import json
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
HOOKS_FILE = REPO_ROOT / "codex" / "hooks.json"
INSTALLER = REPO_ROOT / "install.sh"
README = REPO_ROOT / "README.md"


class InstallationTests(unittest.TestCase):
    def test_codex_stop_hook_configuration(self):
        self.assertTrue(HOOKS_FILE.is_file(), "codex/hooks.json is missing")
        hooks = json.loads(HOOKS_FILE.read_text(encoding="utf-8"))

        self.assertEqual(
            hooks,
            {
                "hooks": {
                    "Stop": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "/Users/miwashuntaro/.codex/runcat-hook.py",
                                    "timeout": 5,
                                }
                            ]
                        }
                    ]
                }
            },
        )

    def test_installer_maps_codex_hook_files_after_config(self):
        lines = [line.strip() for line in INSTALLER.read_text(encoding="utf-8").splitlines()]
        config_index = lines.index('"codex/config.toml::$HOME/.codex/config.toml"')

        self.assertEqual(
            lines[config_index : config_index + 3],
            [
                '"codex/config.toml::$HOME/.codex/config.toml"',
                '"codex/hooks.json::$HOME/.codex/hooks.json"',
                '"codex/runcat-hook.py::$HOME/.codex/runcat-hook.py"',
            ],
        )

    def test_readme_lists_all_managed_codex_files_and_targets(self):
        readme = README.read_text(encoding="utf-8")

        self.assertIn(
            "| `codex/{config.toml, hooks.json, runcat-hook.py}` "
            "| `~/.codex/{config.toml, hooks.json, runcat-hook.py}` |",
            readme,
        )


if __name__ == "__main__":
    unittest.main()
