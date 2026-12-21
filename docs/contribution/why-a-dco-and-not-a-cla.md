# Why a DCO, and what it does not do

Decision, 31-08-2026; updated when the engine source left this repository after
release 1.6.0. Contributions are certified with the Developer Certificate of
Origin, signed off per commit with `git commit -s`. There is no CLA, and with
one licence in this repository none is needed.

## What each instrument actually does

| | DCO | CLA |
|---|---|---|
| certifies | the contributor had the right to submit it | that, **plus** a grant to us |
| gives us the right to relicense their code | **no** | yes |
| cost | nothing; one line per commit | a lawyer, and a signing process |
| precedent | the Linux kernel | varied |

The DCO answers "was this yours to give". A CLA additionally answers "may
PDFluent ship it under different terms". Those are different questions and only
the second one needs a lawyer, because it is an assignment of rights.

## Why the second question no longer comes up

On 31-08-2026 the engine in this repository was offered under two licences, and
that construction needed every line of it to be relicensable by us: an outside
contribution merged without that right would have blocked the second licence.
The decision then was to defer a CLA until the first outside pull request.

That condition is gone. From release 1.6.0 the engine is published under the MIT
licence, and since the old engine source left this tree everything here is MIT
as well. A contribution is received under the MIT licence and goes out under the
MIT licence; nothing here is offered on other terms, so nothing needs to be
relicensed, and a contribution needs no grant beyond the licence it arrives
under. The DCO is the whole of what is asked.

The 31-08-2026 version of this document, with the reasoning for the two-licence
period, is in the git history.

## What the gates enforce

The sign-off itself, in both places a commit can arrive:
`every_commit_since_the_cutoff_is_signed.py` before a push, and
`licence_signoff.py` on the pull request, the second matching each sign-off
against the commit's own author. Since 05-09-2026 both also refuse a
`Co-authored-by:` address that appears in no sign-off, because a co-author is
in that trailer and in no field git exposes.

## How to contribute under the DCO

Every commit carries a sign-off line matching the author:

```
Signed-off-by: Your Name <your.email@example.com>
```

`git commit -s` adds it. By adding it you certify the DCO in
`docs/contribution/DCO.txt`, which is the Linux Foundation's text, verbatim.
`CONTRIBUTING.md` says the same thing where a contributor will actually look.

A commit written by two people carries a `Co-authored-by:` line for the second
one. That trailer certifies nothing on their behalf, so they add their own
`Signed-off-by:` line beside the author's; both gates refuse a co-author who
signed off on nothing.

Sign-off is about provenance. It is not an assignment: your contribution stays
yours, under the MIT licence it was sent under.
