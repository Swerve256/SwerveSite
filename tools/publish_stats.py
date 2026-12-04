"""Build or retry publication of the validated public stats snapshot.

The live checkout and its Git index are never used for publication. A durable,
local pending snapshot survives an interrupted process; Git writes occur in a
throwaway clone. Retrying a queued snapshot does not invoke the database.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = "data/stats.json"
UPSTREAM = "https://github.com/Swerve256/SwerveSite.git"
MAX_BYTES = 1024 * 1024
LISTS = {
    "streak_leaders": "streak", "attendance_leaders": "streams",
    "watchtime_leaders": "watch_minutes", "top_chatters": "messages",
    "all_time_chatters": "messages",
}


class PublishError(Exception):
    def __init__(self, code, message, returncode=None):
        super().__init__(message)
        self.code, self.returncode = code, returncode


def checked(condition, code, message):
    if not condition:
        raise PublishError(code, message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stamp(value):
    try:
        out = datetime.fromisoformat(value)
        if out.utcoffset() is not None:
            return out
    except (TypeError, ValueError):
        pass
    raise PublishError("invalid_snapshot", "generated_at must include a time zone.")


def validate(payload):
    def fields(obj, keys):
        checked(isinstance(obj, dict) and set(obj) == set(keys),
                "invalid_snapshot", "Snapshot does not match the public stats schema.")

    def count(x):
        return type(x) is int and x >= 0

    fields(payload, ("generated_at", "latest_stream", "all_time", *LISTS))
    stamp(payload["generated_at"])
    latest = payload["latest_stream"]
    fields(latest, ("stream_id", "date", "title", "game", "duration",
                    "messages", "unique_chatters", "top_chatter"))
    try:
        date.fromisoformat(latest["date"])
    except (ValueError, TypeError):
        raise PublishError("invalid_snapshot", "Latest stream date is invalid.") from None
    checked(all(isinstance(latest[k], str) for k in ("title", "game", "duration", "top_chatter"))
            and count(latest["stream_id"]) and latest["stream_id"] > 0
            and count(latest["messages"]) and count(latest["unique_chatters"])
            and latest["unique_chatters"] <= latest["messages"],
            "invalid_snapshot", "Latest stream metadata or totals are invalid.")
    totals = payload["all_time"]
    fields(totals, ("validated_streams", "total_streams", "total_messages", "unique_chatters"))
    checked(all(count(v) for v in totals.values()) and
            totals["total_streams"] >= totals["validated_streams"] > 0,
            "invalid_snapshot", "All-time totals are invalid.")
    for name, metric in LISTS.items():
        checked(isinstance(payload[name], list), "invalid_snapshot", "Leaderboard must be a list.")
        for row in payload[name]:
            fields(row, ("username", metric))
            checked(isinstance(row["username"], str) and count(row[metric]),
                    "invalid_snapshot", "Leaderboard row is invalid.")
    return payload


def read_snapshot(path, expected_sha=None):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    checked(len(raw) <= MAX_BYTES, "invalid_snapshot", "Snapshot exceeds the size limit.")
    if expected_sha:
        checked(hashlib.sha256(raw).hexdigest() == expected_sha.lower(),
                "snapshot_hash", "Snapshot bytes do not match the verified SHA-256.")
    try:
        return validate(json.loads(raw))
    except (ValueError, UnicodeError):
        raise PublishError("invalid_snapshot", "Snapshot is not valid JSON.") from None


def content_digest(payload):
    body = {k: v for k, v in payload.items() if k != "generated_at"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def describe(payload):
    latest = payload["latest_stream"]
    return {"stream_id": latest["stream_id"], "date": latest["date"],
            "generated_at": payload["generated_at"], "digest": content_digest(payload)}


@contextmanager
def writer_lock(path):
    # The OS releases the lock on interruption. The lock file is never unlinked.
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise PublishError("busy", "Another stats publish is already running.") from None
        yield


def load_state(path):
    if not path.exists():
        return {"version": 1, "pending": None, "last_success": None, "last_attempt": None}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(value, dict) and value.get("version") == 1 and
                {"pending", "last_success", "last_attempt"} <= set(value)):
            if value["pending"] is not None:
                validate(value["pending"])
            return value
    except (ValueError, UnicodeError, PublishError):
        pass
    raise PublishError("state_invalid", "Local publication state is unreadable; preserve it for review.")


def save_state(path, state):
    fd, name = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(state, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def run(stage, args, cwd, timeout=35, *, optional_config=False):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    # A parent-provided Git index/worktree must never redirect writes to a live checkout.
    for key in list(env):
        if key in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                   "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"}:
            env.pop(key)
    try:
        result = subprocess.run(args, cwd=cwd, env=env, timeout=timeout,
                                capture_output=True, stdin=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise PublishError("timeout", f"{stage} timed out; retry after checking connectivity.") from None
    except OSError:
        raise PublishError("launch_failed", f"Could not launch {stage}; check local dependencies.") from None
    if optional_config and result.returncode == 1 and not result.stdout and not result.stderr:
        return ""
    if result.returncode:
        details = result.stderr.lower() + result.stdout.lower()
        if (result.returncode & 0xFFFFFFFF) == 0xC000013A:
            code, advice = "interrupted", "Windows interrupted the child process."
        elif any(t in details for t in (b"non-fast-forward", b"fetch first", b"stale info")):
            code, advice = "remote_advanced", "The remote changed. Retry against its current head."
        elif any(t in details for t in (b"authentication failed", b"could not read username", b"permission denied")):
            code, advice = "authentication", "Check the existing Git sign-in and repository access."
        elif b"author identity unknown" in details or b"unable to auto-detect email" in details:
            code, advice = "git_identity", "Configure the approved Git author identity for the publisher."
        else:
            code, advice = "step_failed", "Check the local publisher setup for this stage."
        raise PublishError(code, f"{stage} failed. {advice}", result.returncode)
    return result.stdout.decode("utf-8", errors="replace").strip()


def resolve_git():
    found = shutil.which("git")
    if found:
        return found
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(name)
        if base:
            candidate = Path(base) / ("Programs/Git/cmd/git.exe" if name == "LOCALAPPDATA" else "Git/cmd/git.exe")
            if candidate.is_file():
                return str(candidate)
    raise PublishError("git_missing", "Git was not found in PATH or Windows Git installation folders.")


def may_replace(before, after):
    # Calendar date catches an old recovery export even if its clock stamp is newer.
    return (date.fromisoformat(after["latest_stream"]["date"]) >=
            date.fromisoformat(before["latest_stream"]["date"]) and
            stamp(after["generated_at"]) > stamp(before["generated_at"]))


def git_commit_config(git, source):
    """Reuse the source checkout's author settings, without changing global config."""
    if source is None:
        return []
    args = []
    for key in ("user.name", "user.email"):
        value = run("commit identity", [git, "config", "--get", key], source, optional_config=True)
        checked(bool(value), "git_identity", "The source checkout has no configured Git author identity.")
        args.extend(("-c", f"{key}={value}"))
    signing = run("commit signing", [git, "config", "--bool", "--get", "commit.gpgsign"],
                  source, optional_config=True)
    if signing == "true":
        args.extend(("-c", "commit.gpgsign=true"))
        for key in ("user.signingkey", "gpg.format"):
            value = run("commit signing", [git, "config", "--get", key], source, optional_config=True)
            if value:
                args.extend(("-c", f"{key}={value}"))
    return args


def publish(pending, remote, branch, work_root, step, identity_source):
    git = resolve_git()
    with tempfile.TemporaryDirectory(prefix="clone-", dir=work_root) as scratch:
        root = Path(scratch)
        clone = root / "site"
        step("clone")
        run("clone", [git, "clone", "--depth=1", "--no-tags", "--single-branch",
                      "--branch", branch, "--", remote, str(clone)], root)
        before = read_snapshot(clone / SNAPSHOT)
        if content_digest(before) == content_digest(pending):
            return "already_published", run("read-head", [git, "rev-parse", "HEAD"], clone), before
        checked(may_replace(before, pending), "remote_newer",
                "Remote stats are newer or equally recent with different content. Review the snapshot.")
        step("commit")
        (clone / SNAPSHOT).write_text(json.dumps(pending, indent=2), encoding="utf-8")
        run("stage", [git, "add", "--", SNAPSHOT], clone)
        changed = run("verify-index", [git, "diff", "--cached", "--name-only"], clone)
        checked(changed == SNAPSHOT, "unexpected_diff", "Refusing to commit anything other than stats.json.")
        identity_config = git_commit_config(git, identity_source)
        run("commit", [git, *identity_config, "commit", "-m",
                       f"Publish validated stream stats #{pending['latest_stream']['stream_id']}",
                       "--", SNAPSHOT], clone)
        head = run("read-head", [git, "rev-parse", "HEAD"], clone)
        step("push")
        run("push", [git, "push", "origin", f"HEAD:refs/heads/{branch}"], clone)
        return "pushed", head, pending


def execute(folder, mode="build", *, remote=UPSTREAM, branch="main",
            build=None, recovery=None, stream_id=None, expected_sha=None, identity_source=None):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "state.json"
    with writer_lock(folder / "publisher.lock"):
        state = load_state(path)
        stage = "queue" if mode == "queue" else mode
        def step(name):
            nonlocal stage
            stage = name
            state["last_attempt"] = {"stage": name, "state": "running", "at": now()}
            save_state(path, state)
        try:
            if mode in {"build", "queue"}:
                step(stage)
                if mode == "queue":
                    candidate = read_snapshot(recovery, expected_sha)
                    checked(candidate["latest_stream"]["stream_id"] == stream_id,
                            "wrong_session", "Snapshot does not match the reviewed stream ID.")
                else:
                    with tempfile.TemporaryDirectory(prefix="build-", dir=folder) as scratch:
                        output = Path(scratch) / "stats.json"
                        build(output)
                        candidate = read_snapshot(output)
                pending = state["pending"]
                if pending is None:
                    state["pending"] = candidate
                elif content_digest(pending) != content_digest(candidate):
                    checked(mode != "queue" and may_replace(pending, candidate), "pending_exists",
                            "A different snapshot is pending. Review it before replacing it.")
                    state["pending"] = candidate
                state["last_attempt"] = {"stage": "queue", "state": "pending", "at": now()}
                save_state(path, state)
                if mode == "queue":
                    return "queued"
            pending = state["pending"]
            if pending is None:
                return "no_pending"
            result, commit, published = publish(pending, remote, branch, folder, step, identity_source)
            past = state["last_success"]
            if result == "pushed" or not past or past.get("digest") != content_digest(published):
                state["last_success"] = {**describe(published), "confirmed_at": now(),
                                         "commit": commit, "result": result}
            state["pending"] = None
            state["last_attempt"] = {"stage": "complete", "state": result, "at": now()}
            save_state(path, state)
            return result
        except (PublishError, OSError, KeyboardInterrupt) as err:
            if not isinstance(err, PublishError):
                err = (PublishError("interrupted", "Publisher was interrupted.")
                       if isinstance(err, KeyboardInterrupt) else
                       PublishError("local_io", "Publisher could not read or write a required local file."))
            state["last_attempt"] = {"stage": stage, "state": "failed", "at": now(),
                                     "code": err.code, "error": str(err), "returncode": err.returncode}
            save_state(path, state)
            raise err


def status(folder):
    state = load_state(folder / "state.json")
    attempt = state["last_attempt"]
    if attempt and attempt.get("state") == "running":
        try:
            with writer_lock(folder / "publisher.lock"):
                state = load_state(folder / "state.json")
                attempt = state["last_attempt"]
                if attempt and attempt.get("state") == "running":
                    attempt = {**attempt, "state": "interrupted", "code": "incomplete_attempt",
                               "error": "No completion was recorded. Check pending status before retrying."}
        except PublishError as err:
            if err.code != "busy":
                raise
    return {"pending": describe(state["pending"]) if state["pending"] else None,
            "last_success": state["last_success"], "last_attempt": attempt}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--retry", action="store_true", help="Publish only the saved pending snapshot.")
    group.add_argument("--status", action="store_true", help="Read the local state without publishing.")
    group.add_argument("--queue-verified", type=Path, metavar="FILE",
                       help="Queue an approved recovery export without a push.")
    parser.add_argument("--stream-id", type=int)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    supplied = args.stream_id is not None or args.sha256 is not None
    if ((args.queue_verified and not (args.stream_id and args.stream_id > 0 and args.sha256
                                      and re.fullmatch(r"[0-9a-fA-F]{64}", args.sha256)))
            or (supplied and not args.queue_verified)):
        parser.error("--queue-verified requires --stream-id and --sha256, and vice versa.")
    branch = os.environ.get("SWERVE_SITE_BRANCH", "main")
    checked(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_/-]{0,78}", branch)),
            "invalid_branch", "Invalid publishing branch.")
    default_store = Path(os.environ["LOCALAPPDATA"]) if os.name == "nt" else Path.home() / ".local/state"
    folder = default_store / "SwerveSite" / ("stats-" + hashlib.sha256(branch.encode()).hexdigest()[:12])
    if args.status:
        print(json.dumps(status(folder), indent=2, ensure_ascii=True))
        return
    def build(output):
        run("build", [sys.executable, str(ROOT / "tools" / "build_stats.py"),
                      "--output", str(output)], ROOT)
    result = execute(folder, "queue" if args.queue_verified else "retry" if args.retry else "build",
                     branch=branch, build=build, recovery=args.queue_verified,
                     stream_id=args.stream_id, expected_sha=args.sha256, identity_source=ROOT)
    print("Website stats publisher: " + result)


if __name__ == "__main__":
    try:
        main()
    except PublishError as exc:
        print(f"Website stats publisher: {exc.code}: {exc}", file=sys.stderr)
        raise SystemExit(1)
