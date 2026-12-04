"""Table tests for the chain verifier, `verify.chain` (#27).

The three checkpoints in testdata/good/ are measured vectors, not
hand-computed ones: testdata/PROVENANCE.md says how each was made by
running the archive's own `headHash`. The verifier is written from the
README's description, so `test_vectors_reproduce` is the proof that the
description and the archive agree byte for byte.

Each red case changes one thing in a throwaway git repository and
asserts the exact message, not merely the exit status: a case scored on
exit alone can pass for the wrong reason.

The verifier is called in process (`main(argv)`); a process is started
only for git.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from verify import chain

GOOD = Path(__file__).parent / "testdata" / "good"
HEADS = (
    "787eac210ef9f7e4280da47f635b5bf3a7eb3be7285ef0dc8330e1dfae2bf761",
    "76c4fe1b5dee2af384d2e25c760024d719f2c18b56ead995939344acd9b1219b",
    "dc8311742732510ac75d29789fb75f5166bac4d038cf1c44b96d4c9803f4ed76",
)
# The throwaway repositories must not read the runner's or a
# developer's git configuration: commit signing or hooks there would
# make a case fail for a reason that is not the chain's.
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "verify-chain test",
    "GIT_AUTHOR_EMAIL": "test@invalid",
    "GIT_COMMITTER_NAME": "verify-chain test",
    "GIT_COMMITTER_EMAIL": "test@invalid",
}

if TYPE_CHECKING:
    from collections.abc import Callable

    # pytest types `fixture`'s `ids` with `Any`, which the belt's mypy
    # (`disallow_any_expr`) reds on every fixture. The canon's typed
    # form, belt.testing.typed_pytest, is not importable here: `belt`
    # is on the path of neither this suite's run nor mutmut's. So the
    # one form this file uses is typed here, as that module types it.
    def fixture[**P](function: Callable[P, object], /) -> object:
        """Type pytest's `fixture` over a function (bare form only)."""
        ...

else:
    fixture = pytest.fixture


def load(seq: int) -> dict[str, object]:
    """Load one good checkpoint.

    Returns:
        Good checkpoint `seq` as a dict.

    Raises:
        TypeError: the fixture is not a JSON object.

    """
    value: object = json.loads((GOOD / f"{seq:08d}.json").read_text(encoding="utf-8"))
    if not chain.is_object(value):
        msg = f"good checkpoint {seq} is not a JSON object"
        raise TypeError(msg)
    return value


def write(repo: Path, record: dict[str, object], name: str | None = None) -> None:
    """Write a record the way the archive does: 2-space JSON plus newline."""
    name = name or f"{record['seq']:08d}.json"
    text = json.dumps(record, indent=2) + "\n"
    (repo / "checkpoints" / name).write_text(text, encoding="utf-8")


def git_in(repo: Path, *args: str) -> None:
    """Run git in a throwaway repository, never the one running the tests.

    A pre-push hook exports GIT_DIR and its siblings, and they override
    `git -C`: without stripping them, `git init` here re-initialised the
    PUSHING repository and set its `core.bare` to true (measured on the
    first hooked push of this suite).
    """
    subprocess.run(
        ["git", "-C", str(repo), *args],  # ruff: ignore[start-process-with-partial-path]
        check=True,
        capture_output=True,
        env=chain.git_env(),
    )


@dataclass
class Anchor:
    """A throwaway anchor repository whose main is origin/main."""

    path: Path
    capsys: pytest.CaptureFixture[str]

    def git(self, *args: str) -> None:
        """Run git in the throwaway repository."""
        git_in(self.path, *args)

    def commit(self, message: str) -> None:
        """Commit everything and point origin/main at the result."""
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def publish(self, *seqs: int) -> None:
        """Publish good checkpoints one commit each, as the archive does."""
        for seq in seqs:
            write(self.path, load(seq))
            self.commit(f"checkpoint {seq}")

    def branch(self) -> None:
        """Start a pull request's branch off origin/main."""
        self.git("checkout", "-q", "-b", "change")

    def run_verifier(self) -> tuple[int, str, str]:
        """Run the verifier on the throwaway repository.

        Returns:
            The exit status, stdout and stderr.

        """
        self.capsys.readouterr()
        status = chain.main(["--repo", str(self.path)])
        out, err = self.capsys.readouterr()
        return status, out, err

    def assert_red(self, message: str) -> None:
        """Assert the verifier fails with exactly this message."""
        assert self.run_verifier() == (1, "", f"verify-chain: {message}\n")


@fixture
def anchor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Anchor:
    """Make an empty anchor repository whose main is origin/main.

    Returns:
        The repository, with its genesis commit made.

    """
    for name, value in GIT_ENV.items():
        monkeypatch.setenv(name, value)
    path = tmp_path / "anchor"
    path.mkdir()
    made = Anchor(path, capsys)
    made.git("init", "-q", "-b", "main")
    (path / "checkpoints").mkdir()
    (path / "checkpoints" / ".gitkeep").write_text("", encoding="utf-8")
    made.commit("genesis")
    return made


def three_verified(how: str) -> tuple[int, str, str]:
    """Say what a green run over the three good checkpoints prints.

    Returns:
        The exit status, stdout and stderr.

    """
    out = (
        f"verify-chain: 3 checkpoint(s) verified, head {HEADS[2]}, "
        f"append-only against {how}\n"
    )
    return 0, out, ""


@pytest.mark.parametrize(("seq", "head"), list(enumerate(HEADS)))
def test_vectors_reproduce(seq: int, head: str) -> None:
    """Each measured head recomputes from the README's description."""
    record = load(seq)
    assert record["head"] == head
    assert chain.canonical_head(record) == head


def test_empty(anchor: Anchor) -> None:
    """No checkpoints yet: passes and says so."""
    anchor.commit("adopt the verifier")
    assert anchor.run_verifier() == (
        0,
        "verify-chain: 0 checkpoints, append-only against HEAD~1\n",
        "",
    )


def test_good_chain_of_three(anchor: Anchor) -> None:
    """Three checkpoints, each published as its own commit."""
    anchor.publish(0, 1, 2)
    assert anchor.run_verifier() == three_verified("HEAD~1")


def test_ignores_the_callers_repository(
    anchor: Anchor,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run as from a hook: GIT_DIR names another repository.

    The verifier must still judge `--repo`, and must leave the other
    repository exactly as it was.
    """
    anchor.publish(0, 1, 2)
    other = tmp_path / "caller"
    other.mkdir()
    git_in(other, "init", "-q", "-b", "main")
    config = (other / ".git" / "config").read_text(encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    assert anchor.run_verifier() == three_verified("HEAD~1")
    assert (other / ".git" / "config").read_text(encoding="utf-8") == config


def test_appending_on_a_branch(anchor: Anchor) -> None:
    """A pull request that adds the next checkpoint is green."""
    anchor.publish(0, 1)
    anchor.branch()
    write(anchor.path, load(2))
    anchor.git("add", "-A")
    anchor.git("commit", "-q", "-m", "checkpoint 2")
    assert anchor.run_verifier() == three_verified("merge-base with origin/main")


def test_wrong_head(anchor: Anchor) -> None:
    """A head that is well-formed but not the record's hash."""
    anchor.publish(0, 1)
    record = load(2)
    record["head"] = "0" * 64
    write(anchor.path, record)
    anchor.assert_red(
        f"checkpoints/00000002.json: head does not recompute (expected {HEADS[2]})",
    )


def test_prev_head_does_not_chain(anchor: Anchor) -> None:
    """A prev_head that is not the previous checkpoint's head."""
    anchor.publish(0, 1)
    record = load(2)
    record["prev_head"] = HEADS[0]
    record["head"] = chain.canonical_head(record)
    write(anchor.path, record)
    anchor.assert_red(
        "checkpoints/00000002.json: prev_head does not chain to seq 1's head",
    )


def test_gap_in_seq(anchor: Anchor) -> None:
    """Seq 0 then seq 2, with seq 1 never published."""
    anchor.publish(0)
    write(anchor.path, load(2))
    anchor.assert_red("checkpoints/00000002.json: seq gap, expected seq 1 next")


def test_extra_field(anchor: Anchor) -> None:
    """A record with a field the README does not define."""
    record = load(0)
    record["note"] = "hello"
    write(anchor.path, record)
    anchor.assert_red("checkpoints/00000000.json: unexpected field 'note'")


def test_changed_earlier_checkpoint(anchor: Anchor) -> None:
    """A consistent rewrite of history: every head re-derived."""
    anchor.publish(0, 1, 2)
    anchor.branch()
    prev = None
    for seq in range(3):
        record = load(seq)
        if seq == 0:
            record["act_count"] = 4
        record["prev_head"] = prev
        record["head"] = chain.canonical_head(record)
        prev = record["head"]
        write(anchor.path, record)
    anchor.git("add", "-A")
    anchor.git("commit", "-q", "-m", "rewrite")
    anchor.assert_red(
        "checkpoints/00000000.json: modified - checkpoints only ever append",
    )


def test_deleted_checkpoint(anchor: Anchor) -> None:
    """Dropping the newest checkpoint leaves a valid but shorter chain."""
    anchor.publish(0, 1, 2)
    anchor.branch()
    anchor.git("rm", "-q", "checkpoints/00000002.json")
    anchor.git("commit", "-q", "-m", "drop")
    anchor.assert_red(
        "checkpoints/00000002.json: deleted - checkpoints only ever append",
    )


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        pytest.param(
            "notes.json",
            "{}\n",
            "checkpoints/notes.json: not a checkpoint name (8-digit seq + .json)",
            id="not-a-checkpoint-name",
        ),
        pytest.param(
            "00000000.json",
            "not json\n",
            "checkpoints/00000000.json: not valid JSON (Expecting value)",
            id="not-json",
        ),
        pytest.param(
            "00000000.json",
            "[]\n",
            "checkpoints/00000000.json: not a JSON object",
            id="not-an-object",
        ),
    ],
)
def test_unreadable_checkpoint(
    anchor: Anchor,
    name: str,
    text: str,
    message: str,
) -> None:
    """A file in checkpoints/ that is not a checkpoint record, by name."""
    (anchor.path / "checkpoints" / name).write_text(text, encoding="utf-8")
    anchor.assert_red(message)


@pytest.mark.parametrize(
    ("field", "value", "problem"),
    [
        pytest.param("merkle_root", None, "missing field 'merkle_root'", id="missing"),
        pytest.param("v", 2, "v is 2, expected 1", id="v"),
        pytest.param("v", True, "v is True, expected 1", id="v-bool"),
        pytest.param("seq", -1, "seq is not a non-negative integer", id="seq"),
        pytest.param(
            "merkle_root",
            "AB" * 32,
            "merkle_root is not 64 lower-case hex characters",
            id="merkle-root",
        ),
        pytest.param(
            "head",
            "0" * 63,
            "head is not 64 lower-case hex characters",
            id="head",
        ),
        pytest.param(
            "prev_head",
            "x",
            "prev_head is neither null nor 64 lower-case hex characters",
            id="prev-head",
        ),
        pytest.param(
            "act_count",
            0,
            "act_count is not a positive integer",
            id="act-count",
        ),
        pytest.param(
            "last_act_id",
            "0193a6f4-1c2d-4e3f-8a4b-5c6d7e8f9a00",
            "last_act_id is not a lower-case UUIDv7",
            id="last-act-id",
        ),
        pytest.param("seq", 1, "seq is 1, the name says 0", id="seq-against-name"),
    ],
)
def test_bad_shape(anchor: Anchor, field: str, value: object, problem: str) -> None:
    """One field of the README's shape broken; `None` removes the field."""
    record = load(0)
    if value is None:
        del record[field]
    else:
        record[field] = value
    write(anchor.path, record, "00000000.json")
    anchor.assert_red(f"checkpoints/00000000.json: {problem}")


def test_prev_head_at_seq_zero(anchor: Anchor) -> None:
    """The first checkpoint names a previous head."""
    record = load(0)
    record["prev_head"] = HEADS[1]
    write(anchor.path, record)
    anchor.assert_red("checkpoints/00000000.json: prev_head must be null at seq 0")


def test_no_checkpoints_directory(anchor: Anchor) -> None:
    """A clone with no checkpoints/ at all."""
    (anchor.path / "checkpoints" / ".gitkeep").unlink()
    (anchor.path / "checkpoints").rmdir()
    anchor.assert_red(f"{anchor.path / 'checkpoints'}: no such directory")


def test_first_commit(anchor: Anchor) -> None:
    """On the first commit there is nothing to compare with."""
    assert anchor.run_verifier() == (
        0,
        "verify-chain: 0 checkpoints, append-only against nothing (the first commit)\n",
        "",
    )


def test_explicit_base(anchor: Anchor) -> None:
    """`--base` names the commit to compare with, and the summary says so."""
    anchor.publish(0, 1, 2)
    anchor.capsys.readouterr()
    status = chain.main(["--repo", str(anchor.path), "--base", "HEAD~2"])
    assert (status, *anchor.capsys.readouterr()) == three_verified("HEAD~2")


def test_explicit_base_that_is_no_commit(anchor: Anchor) -> None:
    """`--base` that names nothing is refused by name."""
    anchor.capsys.readouterr()
    status = chain.main(["--repo", str(anchor.path), "--base", "no-such-ref"])
    assert (status, *anchor.capsys.readouterr()) == (
        1,
        "",
        "verify-chain: --base no-such-ref does not name a commit\n",
    )


def test_no_default_branch(anchor: Anchor) -> None:
    """A clone with no origin/main cannot derive a base."""
    anchor.git("update-ref", "-d", "refs/remotes/origin/main")
    anchor.assert_red("no origin/main to compare with; pass --base REF")


def test_unrelated_history(anchor: Anchor) -> None:
    """A branch that shares no commit with origin/main."""
    anchor.git("checkout", "-q", "--orphan", "unrelated")
    anchor.git("commit", "-q", "--allow-empty", "-m", "unrelated root")
    anchor.assert_red("HEAD shares no history with origin/main")


def test_not_a_work_tree(anchor: Anchor, tmp_path: Path) -> None:
    """A directory that is not a git work tree, with no commit to read."""
    bare = tmp_path / "plain"
    (bare / "checkpoints").mkdir(parents=True)
    anchor.capsys.readouterr()
    status = chain.main(["--repo", str(bare)])
    assert (status, *anchor.capsys.readouterr()) == (
        1,
        "",
        "verify-chain: not inside a git work tree with a commit\n",
    )
