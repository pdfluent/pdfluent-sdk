# Contributing to PDFluent

## How a change gets in

Fork, branch, open a pull request against `main`. There is no other route: it
takes fast-forwards only and force-pushes to it are refused.

This repository holds the framework integrations, the examples and the checks
around them. The engine itself is not built here; it comes from the `pdfluent`
releases on PyPI, npm, crates.io, NuGet and Maven. A bug in the engine is
welcome as an issue here.

**Two checks are required, and both must pass.**

| Check | What it refuses |
|---|---|
| No commit publishes a personal address | a commit authored from an address that maps to no account, so the work counts towards nobody and publishes somebody's inbox |
| Every commit carries a sign-off | a commit written since the DCO landed without a matching `Signed-off-by` — see below |

Both live in `.github/workflows/public-pull-request.yml`, both run on a hosted
runner, and both run their own tests first: a guard that has not proved it can
go red says nothing when it is green. The same workflow runs every integration's
tests against the engine release from PyPI.

**Before you open it**, run what the checks run for the package you changed:

```
pip install pytest pyyaml "pdfluent>=1.6.0"
python3 scripts/ci/integrations_say_one_thing.py
pip install --no-deps integrations/langchain-pdfluent
pytest integrations/langchain-pdfluent/tests -q
```

One fix per pull request. A fix without a regression test is not finished — the
rule this repository holds itself to is that nothing is done if no test that
runs in CI covers it.

**A vulnerability does not go in a pull request or a public issue.**
[SECURITY.md](SECURITY.md) says where it goes.


## Sign off every commit

```
git commit -s
```

That adds one line, `Signed-off-by: Your Name <your@address>`, and by adding it
you certify the Developer Certificate of Origin in `docs/contribution/DCO.txt`:
that the work is yours to give.

Everything here is under the MIT licence (`LICENSE`), and a contribution is
received under it. The sign-off is what lets us, and everyone who uses this code
after us, rely on that: it records that the person who sent the work had the
right to send it under that licence.

Two gates enforce it: `scripts/ci/every_commit_since_the_cutoff_is_signed.py`
before a push, and `scripts/ci/licence_signoff.py` on the pull request. Both
apply from the cutoff recorded in those files — history written before the
decision is not signed retroactively.

**If you wrote it with somebody else,** the `Co-authored-by:` trailer names them
and certifies nothing on their behalf. They add their own `Signed-off-by:` line;
both gates refuse a co-author who signed off on nothing, because a co-author is
recorded in that trailer and in no field git otherwise exposes.

### What a sign-off does not do

It certifies provenance; it assigns nothing. No CLA is needed: a contribution
is received under the MIT licence, the licence everything else here is under.
The reasoning is in `docs/contribution/why-a-dco-and-not-a-cla.md`.
