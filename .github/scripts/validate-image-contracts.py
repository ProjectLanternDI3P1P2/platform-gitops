"""Exercise the delivery step against simulated docker cp archives without a registry."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


WORKFLOW = Path(__file__).resolve().parents[1] / "workflows/publish-and-promote.yaml"
STEPS = yaml.safe_load(WORKFLOW.read_text())["jobs"]["publish"]["steps"]
CHECK = next(step for step in STEPS if step.get("id") == "contracts")
DOCKER = """
docker() {
  case "$1" in
    image) echo sha256:local ;;
    create) [[ "$*" == "create --pull=never sha256:local" ]] && echo container ;;
    cp) [[ "$2" == container:/app/* && "$3" == - ]] && tar cf - "${2##*/}" ;;
    rm) touch cleaned ;;
    *) return 1 ;;
  esac
}
"""


class ImageContractTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.deps = self.folder / "Reward.Presentation.deps.json"
        self.expected = {
            "Reward.Contracts": {"version": "13.0.0"},
            "Dungeon.Contracts": {
                "version": "14.0.0",
                "sha256": hashlib.sha256(b"package").hexdigest(),
            },
        }
        self.runtime = {}
        self.manifest = {
            "runtimeTarget": {"name": "framework"},
            "libraries": {},
            "targets": {"framework": self.runtime},
        }
        for package, version in (("Reward", "13.0.0"), ("Dungeon", "14.0.0"), ("MediatR", "2.0.1")):
            name = package + ".Contracts"
            key = name + "/" + version
            dll = name + ".dll"
            self.manifest["libraries"][key] = {}
            self.runtime[key] = {"runtime": {dll: {"assemblyVersion": version + ".0"}}}
            (self.folder / dll).write_bytes(b"package")

    def check_delivery(self, valid, *, empty=False):
        self.deps.write_text("" if empty else json.dumps(self.manifest))
        output = self.folder / "output"
        result = subprocess.run(
            ["bash", "-c", DOCKER + CHECK["run"]],
            cwd=self.folder,
            capture_output=True,
            text=True,
            env=dict(
                os.environ,
                EXPECTED_CONTRACTS=json.dumps(self.expected),
                GITHUB_SHA="commit",
                GITHUB_OUTPUT=str(output),
                APPLICATION="rewards",
            ),
        )
        self.assertTrue((self.folder / "cleaned").exists(), result.stderr)
        self.assertEqual(result.returncode == 0, valid, result.stderr)
        if valid:
            self.assertEqual(output.read_text(), "image_id=sha256:local\n")
        else:
            self.assertFalse(output.exists())

    def test_checks_before_push_and_tags_verified_image(self):
        publish = next(step for step in STEPS if step.get("name") == "Tag and push image")
        self.assertLess(STEPS.index(CHECK), STEPS.index(publish))
        self.assertIn("steps.contracts.outputs.image_id", publish["env"]["VERIFIED_IMAGE"])
        self.check_delivery(True)

    def test_missing_restore_output(self):
        self.expected.clear()
        self.check_delivery(False)

    def test_empty_manifest(self):
        self.check_delivery(False, empty=True)

    def test_unexpected_preview(self):
        self.runtime["Combat.Contracts/8.0.0-pr22.1"] = {}
        self.check_delivery(False)

    def test_different_assembly_version(self):
        dll = self.runtime["Dungeon.Contracts/14.0.0"]["runtime"]["Dungeon.Contracts.dll"]
        dll["assemblyVersion"] = "15.0.0.0"
        self.check_delivery(False)

    def test_substituted_dll(self):
        (self.folder / "Dungeon.Contracts.dll").write_bytes(b"other")
        self.check_delivery(False)

    def test_missing_own_dll(self):
        (self.folder / "Reward.Contracts.dll").unlink()
        self.check_delivery(False)


if __name__ == "__main__":
    unittest.main()
