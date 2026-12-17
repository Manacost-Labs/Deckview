"""Exercise the release gate and symlink switch in an isolated sandbox."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "deploy/github_deploy.sh"
SHA = "a" * 40


class DeployTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.evidence = self.root / SHA
        self.evidence.mkdir()
        self.marker = self.evidence / "result.json"
        # Byte fixtures only. No image generation or external services.
        hashes = {}
        for name in ("reno-30.png", "reno-40.png"):
            data = b"\x89PNG\r\n\x1a\n" + name.encode()
            (self.evidence / name).write_bytes(data)
            hashes[name] = hashlib.sha256(data).hexdigest()
        self.result = dict(sha=SHA, unittest="passed", reno="passed", png_sha256=hashes)

    def invoke(self, **env):
        return subprocess.run(
            ["bash", str(SCRIPT), SHA], capture_output=True, text=True,
            env=dict(HOME=str(self.root), PATH=f"{self.root}:/usr/bin:/bin",
                     DECKVIEW_DEPLOY_BASE=str(self.root), DECKVIEW_COLAB_RESULTS=str(self.root),
                     **env),
        )

    def test_gate_precedes_release_creation(self):
        for changes in (None, {"sha": "b" * 40}, {"unittest": "failed"},
                        {"reno": "failed"}, {"png_sha256": {}}):
            if changes is not None:
                self.marker.write_text(json.dumps(self.result | changes))
            self.assertNotEqual(self.invoke().returncode, 0)
            self.assertFalse((self.root / "releases").exists())
        self.marker.write_text(json.dumps(self.result))
        (self.evidence / "reno-30.png").write_bytes(b"corrupt")
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse((self.root / "releases").exists())

    def test_health_failure_restores_previous_release(self):
        self.marker.write_text(json.dumps(self.result))
        (self.root / "shared").mkdir()
        (self.root / "shared/.env").touch()
        previous = self.root / "previous"
        previous.mkdir()
        current = self.root / "current"
        current.symlink_to(previous)
        release = self.root / "releases" / SHA
        for folder in (".git", "db", "rust/deckview_core", ".venv/bin"):
            (release / folder).mkdir(parents=True)
        for name, body in {
            "git": "exit 0", "curl": "exit 1", "sleep": "exit 0",
            "sudo": 'readlink "$HOME/current" >> "$HOME/restarts"',
            "python3": 'if [ "$1" = -I ]; then exec /usr/bin/python3 "$@"; fi',
            ".venv/bin/python": '[ "$2" = pip ] || exit 99',
            ".venv/bin/maturin": "exit 0",
        }.items():
            script = (release if name.startswith(".venv") else self.root) / name
            script.write_text("#!/bin/sh\n" + body + "\n")
            script.chmod(0o700)
        proc = self.invoke()
        self.assertEqual(proc.returncode, 6, proc.stderr)
        self.assertEqual(current.resolve(), previous)
        self.assertEqual((self.root / "restarts").read_text().splitlines(),
                         [str(release), str(previous)])
