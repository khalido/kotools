"""scripts/pre-push: a push that adds a private word is stopped, whatever form it takes."""

import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).parents[1] / "scripts" / "pre-push"


class Repo:
    def __init__(self, tmp: Path):
        self.dir, self.words = tmp / "work", tmp / "cfg" / "private-words.txt"
        self.words.parent.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env |= {"KO_CONFIG_DIR": str(self.words.parent), "GIT_CONFIG_GLOBAL": os.devnull}
        subprocess.run(["git", "init", "-q", "--bare", str(tmp / "remote")], check=True, env=self.env)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.dir)], check=True, env=self.env)
        for args in (["config", "user.name", "T"], ["config", "user.email", "t@x.com"], ["remote", "add", "origin", str(tmp / "remote")]):
            self.git(*args)
        # installed with the docstring's own commands, so a broken install line fails here
        (self.dir / ".git/hooks").mkdir(exist_ok=True)
        (self.dir / "scripts").mkdir()
        (self.dir / "scripts/pre-push").symlink_to(HOOK)
        install = [line for line in HOOK.read_text().splitlines() if line.startswith(("  printf ", "  chmod "))]
        subprocess.run("\n".join(install), shell=True, check=True, cwd=self.dir)
        self.words.write_text("# people\n\nZorba\nAnn Lee\n")
        self.commit("a.txt", "hi\n", "one")
        assert self.push() == (0, "")

    def git(self, *args):
        return subprocess.run(["git", *args], check=False, cwd=self.dir, env=self.env, capture_output=True, text=True)

    def commit(self, name: str, content: str | bytes, message: str = "more"):
        data = content.encode() if isinstance(content, str) else content
        (self.dir / name).write_bytes(data)
        self.git("add", name)
        assert self.git("commit", "-q", "-m", message).returncode == 0

    def push(self, ref: str = "main"):
        r = self.git("push", "-q", "origin", ref)
        return r.returncode, r.stderr


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


@pytest.mark.parametrize(("name", "content", "message"), [
    ("a.txt", "met ZORBA today\n", "more"),
    ("a.txt", "++ zorba\n", "more"),
    ("a.txt", "hi\n\nyes\n", "for ann lee"),
    ("zorba_notes.md", "x\n", "more"),
    ("zorba.empty", "", "more"),
    ("zorba2.png", b"\x89PNG\0\0", "more"),
    ("a.txt", "x\fzorba\ry\u2028z\n", "more"),
    ("a.txt", "see ann_lee.md\n", "more"),
    ("a.txt", "word " * 100 + "zorba\n", "more"),
])
def test_a_private_word_stops_the_push(repo, name, content, message) -> None:
    repo.commit(name, content, message)
    code, err = repo.push()
    assert code == 1 and "push stopped: private words" in err
    assert "zorba" in err.lower() or "ann" in err


def test_a_word_removed_by_a_later_commit_still_stops_the_push(repo) -> None:
    repo.commit("a.txt", "zorba\n")
    repo.commit("a.txt", "clean\n")
    assert repo.push()[0] == 1


def test_a_word_added_while_merging_stops_the_push(repo) -> None:
    repo.git("checkout", "-q", "-b", "side")
    repo.commit("b.txt", "side\n")
    repo.git("checkout", "-q", "main")
    repo.commit("c.txt", "main\n")
    assert repo.git("merge", "-q", "--no-commit", "--no-ff", "side").returncode == 0
    repo.commit("a.txt", "zorba\n", "merge")
    assert repo.push()[0] == 1


def test_author_and_branch_names_are_checked(repo) -> None:
    repo.git("branch", "zorba-fix")
    assert repo.push("zorba-fix")[0] == 1
    repo.git("config", "user.email", "me@zorba.com")
    repo.commit("a.txt", "fine\n")
    assert repo.push()[0] == 1


def test_a_file_git_cannot_read_stops_the_push_but_deleting_it_does_not(repo) -> None:
    repo.commit("notes.txt", "zorba\n".encode("utf-16"))
    code, err = repo.push()
    assert code == 1 and "not readable as text" in err and "notes.txt" in err
    assert repo.git("push", "-q", "--no-verify", "origin", "main").returncode == 0
    repo.git("rm", "-q", "notes.txt")
    repo.git("commit", "-q", "-m", "remove it")
    assert repo.push() == (0, "")


def test_a_tag_message_is_checked(repo) -> None:
    repo.git("tag", "-a", "v1", "-m", "thanks Zorba")
    code, err = repo.push("v1")
    assert code == 1 and "tag message" in err


def test_ordinary_pushes_pass(repo) -> None:
    repo.commit("a.txt", "Zorbas, Joann Lee\n")  # parts of longer words
    repo.commit("uv.lock", "zorba\n")  # lock files aren't checked
    assert repo.push() == (0, "")
    repo.git("branch", "b")
    assert repo.push("b") == (0, "") and repo.push(":b") == (0, "")


@pytest.mark.parametrize("words", [None, "# nothing yet\n"])
def test_no_list_stops_the_push(repo, words) -> None:
    repo.words.unlink() if words is None else repo.words.write_text(words)
    repo.commit("a.txt", "fine\n")
    assert repo.push()[0] == 1
