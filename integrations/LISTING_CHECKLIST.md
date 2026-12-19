# Before an integration is proposed for a third-party listing

A framework's integration directory, a marketplace or an awesome-list is reviewed
by people who read the package page, the repository and the website side by side.
Run this list against what they will see, not against the source tree.

`scripts/ci/integrations_say_one_thing.py` checks items 2, 4 and 5 for the source
on every push. Items 1, 3 and 6 are about what is published, so they are checked
by hand, on the registry and on the public repository.

1. **The licence agrees everywhere.** The registry page (PyPI or npm), the public
   repository's `LICENSE` and package README, and pdfluent.com/license say the
   same thing for the package and for the engine it calls. A release that changed
   the licence is not finished until every integration package has been released
   after it.
2. **Nothing on the package page is out of date.** No "not generally available",
   "early access", "coming soon" or "after release". Every figure, price or
   performance statement carries a claim ID, as the README claim check requires.
3. **A green CI run is public.** The `integrations` job of
   `.github/workflows/public-pull-request.yml` on `pdfluent/pdfluent-sdk` has run
   green on the framework's current major release. Link that run in the proposal.
4. **Supported versions match what CI tests.** `requires-python`, the framework
   bound and the engine floor in the manifest are the ones the CI job installs.
5. **The engine floor is an MIT release.** No install path resolves an engine
   published under other terms.
6. **No open security defect** in the package: search the tracker for the
   package name before filing.

Record the run and the outcome on the listing's tracker issue.
