from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import verify_images as gate
from test_topology import render


class ImageTests(unittest.TestCase):
    def test_api_and_migration_use_the_same_pinned_release(self):
        for app in gate.REQUIREMENTS:
            with self.subTest(app=app):
                docs = render(f"apps/{app}/overlays/k3s")
                tag, pinned = gate.resolve_image(app, docs)
                self.assertTrue(tag.startswith("v"))
                self.assertIn("@sha256:", pinned)
                job, = (r for r in docs if r["kind"] == "Job")
                job["spec"]["template"]["spec"]["containers"][0]["image"] = pinned
                with self.assertRaisesRegex(ValueError, "divergent"):
                    gate.resolve_image(app, docs)
                for resource in docs:
                    if resource["kind"] in ("Job", "Deployment"):
                        resource["spec"]["template"]["spec"]["containers"][0]["image"] = pinned.split("@")[0]
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    gate.resolve_image(app, docs)

    @patch("verify_images.read_command")
    def test_compatibility_is_checked_at_the_tag_not_at_head(self, command):
        for app, checks in gate.REQUIREMENTS.items():
            revision = "a" * 40
            command.reset_mock()
            command.side_effect = [revision] + [" ".join(markers) for markers in checks.values()]
            self.assertEqual(revision, gate.inspect_source(app, "v1.0.0", Path("/src")))
            self.assertEqual("refs/tags/v1.0.0^{commit}", command.call_args_list[0].args[-1])
            self.assertTrue(all(call.args[-1].startswith(revision + ":") for call in command.call_args_list[1:]))
            command.side_effect = [revision, "legacy only"]
            with self.assertRaisesRegex(ValueError, "incompatible"):
                gate.inspect_source(app, "v1.0.0", Path("/src"))
            command.side_effect = [revision, subprocess.CalledProcessError(128, ["git"])]
            with self.assertRaisesRegex(ValueError, "ne contient pas"):
                gate.inspect_source(app, "v1.0.0", Path("/src"))

    @patch("verify_images.read_command")
    def test_wrong_digest_repository_or_revision_cannot_pass(self, command):
        revision = "a" * 40
        pinned = f"{gate.REGISTRY}/reward-backend@sha256:" + "b" * 64
        origin = f"{gate.ORGANIZATION}/reward-backend"
        def metadata(digest=pinned, source=origin, sha=revision):
            return "\n".join((json.dumps([digest]), source, sha))
        command.return_value = metadata()
        gate.inspect_image("rewards", pinned, revision)
        for wrong in (metadata(digest="wrong"), metadata(source="unknown"), metadata(sha="c" * 40)):
            command.return_value = wrong
            with self.assertRaises(ValueError):
                gate.inspect_image("rewards", pinned, revision)

    @patch("verify_images.inspect_image")
    @patch("verify_images.inspect_source", return_value="a" * 40)
    def test_baseline_requires_all_five_images_and_prevents_regressions(self, _source, image):
        with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
            self.assertEqual(0, gate.check(gate.REQUIREMENTS, Path("/src"), baseline=True))
        baseline = json.loads(output.getvalue())
        self.assertEqual(set(gate.REQUIREMENTS), set(baseline))
        images = {app: (entry["tag"], entry["image"]) for app, entry in baseline.items()}
        gate.check_baseline(baseline, images)
        with self.assertRaisesRegex(ValueError, "cinq versions"):
            gate.check_baseline({}, images)
        tag, pinned = images["rewards"]
        for invalid in (("v0.0.0", pinned), (tag, pinned[:-1] + ("a" if pinned[-1] != "a" else "b"))):
            with self.assertRaisesRegex(ValueError, "antérieure"):
                gate.check_baseline(baseline, {**images, "rewards": invalid})
        for problem, expected in ((ValueError("incompatible"), 1), (FileNotFoundError(), 2)):
            image.side_effect = problem
            with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
                self.assertEqual(expected, gate.check(gate.REQUIREMENTS, Path("/src"), baseline=True))
            self.assertEqual("", output.getvalue())
