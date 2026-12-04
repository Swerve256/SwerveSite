"""Exercise publisher against a disposable bare remote and synthetic snapshots."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import publish_stats as pub


def fixture(sid, day, *, messages=10):
    return {
        "generated_at": f"2026-12-{day:02}T20:00:00-06:00",
        "latest_stream": {
            "stream_id": sid, "date": f"2026-12-{day:02}", "title": "Synthetic",
            "game": "", "duration": "1h 10m", "messages": messages,
            "unique_chatters": 3, "top_chatter": "Fixture",
        },
        "all_time": {"validated_streams": sid, "total_streams": sid + 1,
                     "total_messages": 50 + messages, "unique_chatters": 3},
        **{k: [{"username": "Fixture", field: 3}] for k, field in pub.LISTS.items()},
    }


class PublisherTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manual = self.root / "original-checkout"
        self.manual.mkdir()
        self.remote = self.root / "remote.git"
        self.state = self.root / "publisher-state"
        env = patch.dict(os.environ, {"GIT_AUTHOR_NAME": "Fixture",
                         "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                         "GIT_COMMITTER_NAME": "Fixture",
                         "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
                         "GIT_CONFIG_GLOBAL": os.devnull,
                         "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.git(self.root, "init", "--bare", "--initial-branch=main", str(self.remote))
        self.git(self.manual, "init", "--initial-branch=main")
        (self.manual / "data").mkdir()
        self.write(self.manual / pub.SNAPSHOT, fixture(199, 1))
        (self.manual / "keep.txt").write_text("production site content")
        self.git(self.manual, "add", ".")
        self.git(self.manual, "commit", "-m", "Fixture")
        self.git(self.manual, "push", str(self.remote), "HEAD:main")
        self.first = self.head()
        self.write(self.manual / pub.SNAPSHOT, fixture(200, 3))
        self.git(self.manual, "add", "--", pub.SNAPSHOT)
        (self.manual / "keep.txt").write_text("unrelated local change")
        self.index = self.git(self.manual, "diff", "--cached")
        self.dirty = self.git(self.manual, "status", "--porcelain")

    def git(self, root, *args):
        return subprocess.check_output(["git", "-C", str(root), *args],
                                       text=True, stderr=subprocess.PIPE).strip()

    def head(self):
        return self.git(self.remote, "rev-parse", "main")

    def write(self, path, payload):
        path.write_text(json.dumps(payload), encoding="utf-8")

    def queue(self, payload=None, **kw):
        p = self.root / "verified.json"
        self.write(p, payload or fixture(200, 3))
        opts = {"recovery": p, "stream_id": 200,
                "expected_sha": hashlib.sha256(p.read_bytes()).hexdigest()}
        opts.update(kw)
        return pub.execute(self.state, "queue", remote=str(self.remote), **opts)

    def retry(self):
        return pub.execute(self.state, "retry", remote=str(self.remote))

    def test_recovery_requires_explicit_retry_and_preserves_checkout(self):
        self.assertEqual(self.queue(), "queued")
        self.assertEqual(self.head(), self.first)
        self.assertEqual(pub.status(self.state)["pending"]["stream_id"], 200)
        self.assertEqual(self.retry(), "pushed")
        self.assertNotEqual(self.head(), self.first)
        self.assertEqual(self.git(self.remote, "show", "--format=", "--name-only", "main"), pub.SNAPSHOT)
        self.assertEqual(self.git(self.manual, "diff", "--cached"), self.index)
        self.assertEqual(self.git(self.manual, "status", "--porcelain"), self.dirty)
        self.assertEqual(self.git(self.manual, "rev-parse", "HEAD"), self.first)

    def test_duplicate_does_not_commit_or_overwrite_success_time(self):
        self.queue()
        self.retry()
        first, saved = self.head(), pub.status(self.state)["last_success"]
        self.assertEqual(self.retry(), "no_pending")
        refreshed = fixture(200, 3)
        refreshed["generated_at"] = "2026-12-03T23:00:00-06:00"
        self.queue(refreshed)
        self.assertEqual(self.retry(), "already_published")
        self.assertEqual(self.head(), first)
        self.assertEqual(pub.status(self.state)["last_success"], saved)

    def test_failed_push_preserves_pending_and_can_retry(self):
        self.queue()
        original = pub.run
        def fail(stage, *args):
            if stage == "push":
                raise pub.PublishError("remote_advanced", "Remote changed", 1)
            return original(stage, *args)
        with patch.object(pub, "run", side_effect=fail):
            with self.assertRaisesRegex(pub.PublishError, "Remote changed"):
                self.retry()
        result = pub.status(self.state)
        self.assertEqual(result["pending"]["stream_id"], 200)
        self.assertEqual(result["last_attempt"]["code"], "remote_advanced")
        self.assertEqual(self.head(), self.first)
        self.assertEqual(self.retry(), "pushed")

    def test_interrupt_after_remote_acceptance_recovers_no_duplicate(self):
        self.queue()
        original = pub.run
        def lose_reply(stage, *args):
            result = original(stage, *args)
            if stage == "push":
                raise KeyboardInterrupt
            return result
        with patch.object(pub, "run", side_effect=lose_reply):
            with self.assertRaisesRegex(pub.PublishError, "interrupted"):
                self.retry()
        commit = self.head()
        self.assertNotEqual(commit, self.first)
        self.assertEqual(self.retry(), "already_published")
        self.assertEqual(self.head(), commit)

    def test_older_recovery_cannot_replace_newer_public_snapshot(self):
        self.queue(fixture(201, 4), stream_id=201)
        self.retry()
        commit = self.head()
        self.queue()
        with self.assertRaisesRegex(pub.PublishError, "Remote stats are newer"):
            self.retry()
        self.assertEqual(self.head(), commit)
        self.assertEqual(pub.status(self.state)["pending"]["stream_id"], 200)

    def test_bad_hash_and_wrong_session_are_refused(self):
        with self.assertRaisesRegex(pub.PublishError, "SHA-256"):
            self.queue(expected_sha="0" * 64)
        with self.assertRaisesRegex(pub.PublishError, "reviewed stream ID"):
            self.queue(stream_id=201)
        self.assertIsNone(pub.status(self.state)["pending"])
        self.assertEqual(self.head(), self.first)

    def test_schema_does_not_allow_unexpected_private_fields(self):
        data = fixture(200, 3)
        data["top_chatters"][0]["user_id"] = "should-not-travel"
        with self.assertRaisesRegex(pub.PublishError, "public stats schema"):
            self.queue(data)
        self.assertEqual(self.head(), self.first)

    def test_build_keeps_older_pending_on_failure_and_retry_never_builds(self):
        self.queue()
        def build(output):
            raise pub.PublishError("step_failed", "my test builder failed")
        with self.assertRaisesRegex(pub.PublishError, "test builder failed"):
            pub.execute(self.state, "build", remote=str(self.remote), build=build)
        self.assertEqual(pub.status(self.state)["pending"]["stream_id"], 200)
        self.assertEqual(pub.execute(self.state, "retry", remote=str(self.remote), build=build), "pushed")

    def test_normal_build_writes_only_its_isolated_destination(self):
        def build(output):
            self.assertTrue(output.is_relative_to(self.state))
            self.write(output, fixture(200, 3))
        self.assertEqual(pub.execute(self.state, build=build, remote=str(self.remote)), "pushed")
        self.assertEqual(self.git(self.manual, "status", "--porcelain"), self.dirty)

    def test_uses_checkout_local_git_identity_without_touching_global_config(self):
        self.queue()
        self.git(self.manual, "config", "--local", "user.name", "Approved Test Identity")
        self.git(self.manual, "config", "--local", "user.email", "local-fixture@example.invalid")
        names = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                 "GIT_COMMITTER_EMAIL")
        with patch.dict(os.environ):
            for name in names:
                os.environ.pop(name, None)
            result = pub.execute(self.state, "retry", remote=str(self.remote),
                                 identity_source=self.manual)
        self.assertEqual(result, "pushed")
        self.assertEqual(self.git(self.remote, "log", "-1", "--format=%ae"),
                         "local-fixture@example.invalid")
        self.assertEqual(self.git(self.manual, "status", "--porcelain"), self.dirty)

    def test_two_writers_cannot_enter_same_lock(self):
        self.state.mkdir()
        with pub.writer_lock(self.state / "publisher.lock"):
            with self.assertRaisesRegex(pub.PublishError, "already running"):
                self.queue()
        self.assertEqual(self.queue(), "queued")

    def test_windows_exit_is_classified_and_raw_output_not_returned(self):
        with patch.object(pub.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0xC000013A, b"do-not-emit", b"do-not-emit")):
            with self.assertRaises(pub.PublishError) as cm:
                pub.run("push", ["fake"], self.root)
        self.assertEqual(cm.exception.code, "interrupted")
        self.assertNotIn("do-not-emit", str(cm.exception))

    def test_process_loss_leaves_pending_and_explicit_interrupted_status(self):
        self.queue()
        state_path = self.state / "state.json"
        data = pub.load_state(state_path)
        data["last_attempt"] = {"state": "running", "stage": "push"}
        pub.save_state(state_path, data)
        self.assertEqual(pub.status(self.state)["last_attempt"]["state"], "interrupted")
        self.assertEqual(pub.status(self.state)["pending"]["stream_id"], 200)
        self.assertEqual(self.retry(), "pushed")

    def test_corrupt_status_is_not_overwritten_automatically(self):
        self.state.mkdir()
        (self.state / "state.json").write_text("corrupt")
        with self.assertRaisesRegex(pub.PublishError, "preserve it"):
            self.queue()
        self.assertEqual((self.state / "state.json").read_text(), "corrupt")


if __name__ == "__main__":
    unittest.main()
