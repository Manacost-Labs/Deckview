"""Run the deployment shell against a private tree and fake services."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "deploy/github_deploy.sh"
SHA = "a" * 40
UNITS = ["deckview-bot", "deckview-web", "deckview-worker"]


class DeployTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        # Isolate the trusted root and account in a test copy only.
        self.script = root / "deploy.sh"
        self.script.write_text(SCRIPT.read_text().replace(
            'anchor = Path("/")', f'anchor = Path({str(root)!r})'
        ).replace('pwd.getpwnam("debian").pw_uid', 'os.getuid()'))
        self.evidence = root / "results" / SHA
        self.evidence.mkdir(parents=True)
        self.marker = self.evidence / "result.json"
        hashes = {}
        for name in ("reno-30.png", "reno-40.png"):
            data = b"\x89PNG\r\n\x1a\n" + name.encode()
            (self.evidence / name).write_bytes(data)
            hashes[name] = hashlib.sha256(data).hexdigest()
        self.result = dict(sha=SHA, unittest="passed", reno="passed", png_sha256=hashes)
        self.marker.write_text(json.dumps(self.result))
        for folder in (self.evidence.parent, self.evidence):
            folder.chmod(0o755)
        for file in self.evidence.iterdir():
            file.chmod(0o644)
        (root / "shared").mkdir()
        (root / "shared/.env").touch()
        self.previous = root / "previous"
        self.previous.mkdir()
        self.current = root / "current"
        self.current.symlink_to(self.previous)
        self.release = root / "releases" / SHA
        for folder in (".git", "db", "rust/deckview_core", ".venv/bin"):
            (self.release / folder).mkdir(parents=True)
        for name, body in {
            "git": 'touch "$HOME/build"',
            "sleep": "exit 0",
            "curl": """
                readlink "$HOME/current" >> "$HOME/health"
                [ "$FAULT" != health ] || [ "$HOME/current" -ef "$HOME/previous" ]
            """,
            "systemctl": """
                echo "$3" >> "$HOME/checked"
                [ "$FAULT" != inactive ] || [ "$3" != deckview-worker ] ||
                    [ "$HOME/current" -ef "$HOME/previous" ]
            """,
            "sudo": """
                [ "$*" = "systemctl restart deckview-bot deckview-web deckview-worker" ] || exit 99
                readlink "$HOME/current" >> "$HOME/restarts"
                if [ "$HOME/current" -ef "$HOME/previous" ]; then
                    [ "$FAULT" != rollback ]
                else
                    case "$FAULT" in
                        restart|rollback) exit 17 ;;
                        TERM|HUP|INT) kill -"$FAULT" "$PPID" ;;
                    esac
                fi
            """,
            "python3": 'if [ "$1" = -I ]; then exec /usr/bin/python3 "$@"; fi',
            ".venv/bin/python": '[ "$2" = pip ] || exit 99',
            ".venv/bin/maturin": """
                if [ "$FAULT" = replace ]; then
                    marker="$DECKVIEW_COLAB_RESULTS/$1/result.json"
                    cp "$marker" "$marker.new" && mv "$marker.new" "$marker"
                fi
            """.replace("$1", SHA),
        }.items():
            script = (self.release if name.startswith(".venv") else root) / name
            script.write_text("#!/bin/sh\n" + body + "\n")
            script.chmod(0o700)

    def invoke(self, fault=""):
        return subprocess.run(
            ["bash", str(self.script), SHA], capture_output=True, text=True, timeout=10,
            env=dict(HOME=str(self.root), PATH=f"{self.root}:/usr/bin:/bin", FAULT=fault,
                     DECKVIEW_DEPLOY_BASE=str(self.root),
                     DECKVIEW_COLAB_RESULTS=str(self.evidence.parent)),
        )

    def assert_rejected(self):
        proc = self.invoke()
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse((self.root / "build").exists())
        self.assertFalse((self.root / "restarts").exists())

    def test_strict_marker(self):
        self.marker.unlink()
        self.assert_rejected()
        for changes in ({"sha": "b" * 40}, {"unittest": "failed"},
                        {"reno": "failed"}, {"png_sha256": {}}, {"extra": True}):
            self.marker.write_text(json.dumps(self.result | changes))
            self.assert_rejected()
        valid = json.dumps(self.result)
        for bad in ('{"sha":"bogus",' + valid[1:], valid.replace(
                '"png_sha256": {', '"png_sha256": {"reno-30.png":"wrong",')):
            self.marker.write_text(bad)
            self.assert_rejected()
        self.marker.write_text(valid)
        (self.evidence / "reno-30.png").write_bytes(b"corrupt")
        self.assert_rejected()

    def test_permissions_links_and_owner(self):
        for path in (self.marker, self.evidence / "reno-30.png", self.evidence, self.evidence.parent):
            mode = path.stat().st_mode
            path.chmod(mode | 0o020)
            self.assert_rejected()
            path.chmod(mode)
            moved = path.rename(path.with_suffix(".original"))
            path.symlink_to(moved)
            self.assert_rejected()
            path.unlink()
            moved.rename(path)
        self.script.write_text(self.script.read_text().replace("owner = os.getuid()", "owner = -1"))
        self.assert_rejected()

    def test_first_release(self):
        self.current.unlink()
        self.assert_rejected()

    def test_active_sha(self):
        self.current.unlink()
        self.current.symlink_to(self.release)
        self.assert_rejected()

    def test_replaced_marker_even_with_identical_bytes(self):
        proc = self.invoke("replace")
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertFalse((self.root / "restarts").exists())

    def assert_rollback(self, fault, code):
        proc = self.invoke(fault)
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertEqual((self.root / "restarts").read_text().splitlines(),
                         [str(self.release), str(self.previous)])
        self.assertEqual((self.root / "checked").read_text().splitlines()[-3:], UNITS)
        self.assertEqual((self.root / "health").read_text().splitlines()[-1], str(self.previous))

    def test_restart(self):
        self.assert_rollback("restart", 6)

    def test_term(self):
        self.assert_rollback("TERM", 143)

    def test_hup(self):
        self.assert_rollback("HUP", 129)

    def test_int(self):
        self.assert_rollback("INT", 130)

    def test_health(self):
        self.assert_rollback("health", 6)

    def test_worker_down(self):
        self.assert_rollback("inactive", 6)

    def test_failed_rollback_restart(self):
        self.assert_rollback("rollback", 7)

    def test_success(self):
        proc = self.invoke()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.current.resolve(), self.release)
        self.assertEqual((self.root / "checked").read_text().splitlines(), UNITS)
