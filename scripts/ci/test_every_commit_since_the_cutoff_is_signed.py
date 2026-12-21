#!/usr/bin/env python3
"""The sign-off gate bites, in both directions, on real repositories.

Fixtures rather than assertions about the source, because the thing under test
is a decision about commits and the only honest way to ask it is to make some.

The cases below are the ones that were actually wrong before #316: a commit
after the cutoff without a trailer (must fail), the same commit with one (must
pass), a commit written BEFORE the cutoff (must pass -- no retroactive
certification), and a merge commit (must pass, because it cannot carry a trailer
and demanding one made the gate unsatisfiable on every pull request).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WACHT = ROOT / "scripts" / "ci" / "every_commit_since_the_cutoff_is_signed.py"

gevallen: list[tuple[str, bool]] = []


def geval(naam: str, ok: bool, detail: str = "") -> None:
    gevallen.append((naam, ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {naam}" + (f"  -- {detail}" if detail and not ok else ""))


def schone_omgeving(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@invalid",
        "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@invalid",
    })
    env.update(extra)
    return env


def git(*args: str, cwd: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env=schone_omgeving(**extra), check=False)


def cut_at() -> int:
    """The cutoff the guard compiles with."""
    bron = WACHT.read_text()
    m = re.search(r"^CUT_AT = (\d+)$", bron, re.M)
    if not m:
        raise SystemExit("[signoff-test] the guard has no literal CUT_AT to read")
    return int(m.group(1))


def bouw_repo(tmp: Path, cut: int) -> Path:
    r = tmp / "repo"
    r.mkdir()
    git("init", "-q", "-b", "main", ".", cwd=r)
    (r / "a.txt").write_text("een\n")
    git("add", "a.txt", cwd=r)
    # Before the cutoff, and unsigned: must never be demanded.
    git("commit", "-q", "-m", "voor de cutoff, ongetekend",
        cwd=r, GIT_AUTHOR_DATE=f"{cut - 3600} +0000")
    return r


def draai(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(WACHT)], cwd=repo,
                          capture_output=True, text=True,
                          env=schone_omgeving(), check=False)


def main() -> int:
    cut = cut_at()
    print(f"[signoff-test] cutoff the guard compiles with: {cut}")

    # The two cutoffs must not drift apart. public-pull-request.yml derives the same moment, and
    # a guard that disagrees with the job of the same name is worse than either.
    ci = (ROOT / ".github" / "workflows" / "public-pull-request.yml").read_text()
    m = re.search(r"^\s*CUT_AT=(\d+)$", ci, re.M)
    geval("public-pull-request.yml carries the same cutoff as the guard",
          bool(m) and int(m.group(1)) == cut,
          f"public-pull-request.yml={m.group(1) if m else 'absent'} guard={cut}")

    with tempfile.TemporaryDirectory(prefix="signoff-") as raw:
        tmp = Path(raw)
        repo = bouw_repo(tmp, cut)

        # Nothing after the cutoff yet: passes, and says so rather than being silent.
        r = draai(repo)
        geval("a branch with nothing after the cutoff passes", r.returncode == 0,
              r.stdout + r.stderr)

        # After the cutoff, unsigned: must fail.
        (repo / "b.txt").write_text("twee\n")
        git("add", "b.txt", cwd=repo)
        git("commit", "-q", "-m", "na de cutoff, ongetekend",
            cwd=repo, GIT_AUTHOR_DATE=f"{cut + 60} +0000")
        r = draai(repo)
        geval("an unsigned commit after the cutoff is refused", r.returncode == 1,
              f"exit={r.returncode} {r.stdout}{r.stderr}")
        geval("the refusal names the commit rather than a count only",
              "na de cutoff, ongetekend" in (r.stdout + r.stderr),
              (r.stdout + r.stderr)[:160])

        # The same commit, signed: must pass.
        git("commit", "-q", "--amend", "--no-edit", "-s", cwd=repo,
            GIT_AUTHOR_DATE=f"{cut + 60} +0000")
        r = draai(repo)
        geval("the same commit with a sign-off passes", r.returncode == 0,
              f"exit={r.returncode} {r.stdout}{r.stderr}")

        # A CO-AUTHOR WHO CERTIFIED NOTHING (#223).
        #
        # Signed off by its author, so green under every version of this gate
        # before today -- and the second person who wrote it granted nothing. A
        # co-author lives in this trailer and in no field git exposes, which is
        # why a gate reading %ae cannot see them at all.
        (repo / "co.txt").write_text("vier\n")
        git("add", "co.txt", cwd=repo)
        git("commit", "-q", "-m",
            "na de cutoff, door twee mensen, door een getekend\n\n"
            "Co-authored-by: Someone Else <else@invalid>\n"
            "Signed-off-by: Fixture <fixture@invalid>\n",
            cwd=repo, GIT_AUTHOR_DATE=f"{cut + 90} +0000")
        r = draai(repo)
        geval("a co-author who signed off on nothing is refused", r.returncode == 1,
              f"exit={r.returncode} {r.stdout}{r.stderr}")
        geval("the refusal names that co-author",
              "else@invalid" in (r.stdout + r.stderr), (r.stdout + r.stderr)[:200])

        # Their own line certifies their half. With it, green again.
        git("commit", "-q", "--amend", "-m",
            "na de cutoff, door twee mensen, door beiden getekend\n\n"
            "Co-authored-by: Someone Else <else@invalid>\n"
            "Signed-off-by: Fixture <fixture@invalid>\n"
            "Signed-off-by: Someone Else <else@invalid>\n",
            cwd=repo, GIT_AUTHOR_DATE=f"{cut + 90} +0000")
        r = draai(repo)
        geval("and passes once the co-author signs their own half", r.returncode == 0,
              f"exit={r.returncode} {r.stdout}{r.stderr}")

        # A merge commit after the cutoff: must pass. It cannot carry a trailer,
        # and demanding one is what made the CI job unsatisfiable (#316).
        git("checkout", "-q", "-b", "zijtak", "HEAD~1", cwd=repo)
        (repo / "c.txt").write_text("drie\n")
        git("add", "c.txt", cwd=repo)
        git("commit", "-q", "-s", "-m", "zijtak, getekend",
            cwd=repo, GIT_AUTHOR_DATE=f"{cut + 120} +0000")
        git("checkout", "-q", "main", cwd=repo)
        git("merge", "-q", "--no-ff", "--no-edit", "zijtak", cwd=repo,
            GIT_AUTHOR_DATE=f"{cut + 180} +0000")
        r = draai(repo)
        geval("a merge commit after the cutoff does not fail the gate",
              r.returncode == 0, f"exit={r.returncode} {r.stdout}{r.stderr}")

    # A REBASED BRANCH WHOSE UPSTREAM REF IS STALE.
    #
    # This is the case that made every rebased push unpushable on 03-09. The
    # range used to be `@{u}..HEAD`; after a rebase the upstream ref still points
    # at the pre-rebase head, so that range stops meaning "what this push adds"
    # and starts meaning "everything the new base has that the old head did not"
    # -- which is main's own history, unsigned commits and all.
    #
    # The fixture mirrors it exactly: a shared main carrying an UNSIGNED commit
    # written after the cutoff (as master does), a feature branch pushed before
    # that landed, then rebased onto it. The branch's own commit is signed, so
    # the only thing that can fail this is the range.
    with tempfile.TemporaryDirectory(prefix="signoff-rebase-") as raw:
        tmp = Path(raw)
        afstand = tmp / "remote.git"
        git("init", "-q", "--bare", "-b", "main", str(afstand), cwd=tmp)

        werk = tmp / "werk"
        git("clone", "-q", afstand.as_uri(), str(werk), cwd=tmp)
        (werk / "a.txt").write_text("een\n")
        git("add", "a.txt", cwd=werk)
        git("commit", "-q", "-m", "root, voor de cutoff",
            cwd=werk, GIT_AUTHOR_DATE=f"{cut - 3600} +0000")
        git("push", "-q", "origin", "main", cwd=werk)

        git("checkout", "-q", "-b", "tak", cwd=werk)
        (werk / "b.txt").write_text("twee\n")
        git("add", "b.txt", cwd=werk)
        git("commit", "-q", "-s", "-m", "eigen werk, getekend",
            cwd=werk, GIT_AUTHOR_DATE=f"{cut + 60} +0000")
        git("push", "-q", "-u", "origin", "tak", cwd=werk)

        # Somebody else's unsigned commit lands on main, exactly as master's did
        # before this gate existed.
        git("checkout", "-q", "main", cwd=werk)
        (werk / "c.txt").write_text("drie\n")
        git("add", "c.txt", cwd=werk)
        git("commit", "-q", "-m", "andermans werk, ongetekend",
            cwd=werk, GIT_AUTHOR_DATE=f"{cut + 120} +0000")
        git("push", "-q", "origin", "main", cwd=werk)

        git("checkout", "-q", "tak", cwd=werk)
        r = git("rebase", "origin/main", cwd=werk)
        geval("the fixture's rebase succeeded, so the case is real",
              r.returncode == 0, r.stdout + r.stderr)

        # The premise, asserted rather than assumed: the old range really does
        # sweep in the other commit. Without this the case below could pass
        # because the fixture is wrong rather than because the guard is right.
        oud = git("rev-list", "--count", "--no-merges", "origin/tak..HEAD", cwd=werk)
        nieuw_bereik = git("rev-list", "--count", "--no-merges", "HEAD",
                           "--not", "--remotes", cwd=werk)
        geval("the stale upstream range holds more than the branch's own work",
              oud.stdout.strip() == "2" and nieuw_bereik.stdout.strip() == "1",
              f"origin/tak..HEAD={oud.stdout.strip()} on-no-remote={nieuw_bereik.stdout.strip()}")

        r = draai(werk)
        geval("a rebased branch is not asked to sign commits already on the remote",
              r.returncode == 0,
              f"exit={r.returncode} {r.stdout}{r.stderr}")
        geval("and the refusal it used to give named somebody else's commit",
              "andermans werk" not in (r.stdout + r.stderr),
              (r.stdout + r.stderr)[:200])

        # And the fix did not make it toothless: the branch's OWN unsigned
        # commit after the cutoff must still be refused.
        (werk / "d.txt").write_text("vier\n")
        git("add", "d.txt", cwd=werk)
        git("commit", "-q", "-m", "eigen werk, ongetekend",
            cwd=werk, GIT_AUTHOR_DATE=f"{cut + 180} +0000")
        r = draai(werk)
        geval("an unsigned commit of the branch's own is still refused",
              r.returncode == 1, f"exit={r.returncode} {r.stdout}{r.stderr}")
        geval("and that refusal names it",
              "eigen werk, ongetekend" in (r.stdout + r.stderr),
              (r.stdout + r.stderr)[:200])

    mislukt = [n for n, ok in gevallen if not ok]
    print(f"\n  {len(gevallen)} assertion(s) ran, {len(mislukt)} failure(s)")
    return 1 if mislukt else 0


if __name__ == "__main__":
    sys.exit(main())
