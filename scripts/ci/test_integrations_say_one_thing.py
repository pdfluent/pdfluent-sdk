#!/usr/bin/env python3
# Copyright (c) 2026 Innovation Trigger B.V.
#
# Licensed under the MIT licence. See the LICENSE file in this repository --
# that file travels with the copy you received, which a URL does not.
"""The ways `integrations_say_one_thing.py` must go red.

The Haystack maintainers turned our listing down on 18-12-2026 because the
package page said the hosted API was "not generally available yet" weeks after
it launched, and because nothing visible ran the tests. Each case below builds
a small tree with one clean integration, plants one defect, and demands that
the guard refuses it AND names the package. The clean tree must pass, and so
must the real repository: a guard that cannot pass the tree it guards is noise.

Exit codes:
    0  every case went the way it must
    1  one did not
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
GUARD = HERE / "integrations_say_one_thing.py"

# FLOOR: the cases are the specification of what the guard refuses; a shorter
# list is a quietly narrower guard.
FLOOR_CASES = 23

fails: list[str] = []
ran = 0


def expect(what: str, ok: bool, detail: str = "") -> None:
    global ran
    ran += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        fails.append(f"{what}: {detail}")


PYPROJECT = """[project]
name = "{name}"
version = "0.1.0"
license = "MIT"
dependencies = ["framework>=1.0"]

[project.optional-dependencies]
local = ["{engine}"]
"""

WORKFLOW = """name: ci
on: [pull_request]
jobs:
  t:
    runs-on: ubuntu-latest
    steps:
      - name: The integrations' own tests
        run: |
          pip install --no-deps integrations/demo-pdfluent integrations/js-pdfluent
          pytest integrations/demo-pdfluent/tests -q
          bash scripts/release/run_js_tests.sh
"""

MIT_TEXT = "MIT License\n\nCopyright (c) 2026 Innovation Trigger B.V.\n\nPermission is hereby granted, free of charge\n"

JS_SCRIPT = """#!/usr/bin/env bash
cd integrations/js-pdfluent
npm test
"""


def clean_tree(root: pathlib.Path) -> None:
    py = root / "integrations" / "demo-pdfluent"
    (py / "tests").mkdir(parents=True)
    (py / "tests" / "test_demo.py").write_text("def test_x():\n    pass\n")
    (py / "pyproject.toml").write_text(PYPROJECT.format(name="demo-pdfluent", engine="pdfluent>=1.6.0"))
    (py / "README.md").write_text("# demo\n\nAPI mode sends the PDF to the hosted API.\n")
    js = root / "integrations" / "js-pdfluent"
    (js / "tests").mkdir(parents=True)
    (js / "package.json").write_text(json.dumps(
        {"name": "js-pdfluent", "license": "MIT", "dependencies": {"@pdfluent/node": "^1.6.0"}}))
    (js / "README.md").write_text("# js\n")
    for pkg in (py, js):
        (pkg / "LICENSE").write_text(MIT_TEXT)
    # Not a package: the guard must not ask it for anything.
    (root / "integrations" / "marketplaces").mkdir()
    (root / "docs" / "licensing").mkdir(parents=True)
    (root / "docs" / "licensing" / "boundary.toml").write_text(
        '[mit_integration]\ndirs = ["integrations/demo-pdfluent"]\n\n'
        '[[package]]\nmanifest = "integrations/demo-pdfluent/pyproject.toml"\nside = "mit-integration"\n\n'
        '[[package]]\nmanifest = "integrations/js-pdfluent/package.json"\nside = "ours"\n')
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".github" / "workflows" / "ci.yml").write_text(WORKFLOW)
    (root / "scripts" / "release").mkdir(parents=True)
    (root / "scripts" / "release" / "run_js_tests.sh").write_text(JS_SCRIPT)


def run(root: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(GUARD), "--root", str(root)],
                          capture_output=True, text=True, check=False)


def case(what: str, plant, must_name: str) -> None:
    """Plant one defect in a clean tree; the guard must exit 1 and name the package."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        clean_tree(root)
        plant(root)
        r = run(root)
        out = r.stdout + r.stderr
        expect(what, r.returncode == 1 and must_name in out, f"exit {r.returncode}: {out.strip()}")


def edit(rel: str, old: str, new: str):
    def plant(root: pathlib.Path) -> None:
        p = root / rel
        t = p.read_text()
        assert t.count(old) == 1, f"{rel}: {old!r} occurs {t.count(old)}x"
        p.write_text(t.replace(old, new))
    return plant


def main() -> int:
    if not GUARD.is_file():
        print(f"FAIL: {GUARD.relative_to(REPO)} does not exist", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        clean_tree(root)
        r = run(root)
        expect("a clean tree passes", r.returncode == 0, r.stdout + r.stderr)

    py = "integrations/demo-pdfluent"
    js = "integrations/js-pdfluent"

    # Availability: what the Haystack reviewer read on PyPI.
    for phrase in ("which is not generally available yet", "Request early access",
                   "available after release", "Coming soon", "is not yet available"):
        case(f"README saying {phrase!r} is refused",
             edit(f"{py}/README.md", "hosted API.", f"hosted API, {phrase}."), "demo-pdfluent")

    # Engine floor: no install path may resolve an engine before 1.6.0.
    case("an engine floor of 1.2.0 is refused",
         edit(f"{py}/pyproject.toml", "pdfluent>=1.6.0", "pdfluent>=1.2.0"), "demo-pdfluent")
    case("an engine with no lower bound is refused",
         edit(f"{py}/pyproject.toml", "pdfluent>=1.6.0", "pdfluent"), "demo-pdfluent")
    case("an engine floor in the main dependencies is read too",
         edit(f"{py}/pyproject.toml", '"framework>=1.0"', '"framework>=1.0", "pdfluent[ocr]>=1.5.9"'),
         "demo-pdfluent")
    case("an npm engine floor of ^1.1.0 is refused",
         edit(f"{js}/package.json", "^1.6.0", "^1.1.0"), "js-pdfluent")

    # Licence: one statement, MIT, in the manifest, the LICENSE file and the README.
    case("a pyproject licence other than MIT is refused",
         edit(f"{py}/pyproject.toml", 'license = "MIT"',
              'license = "AGPL-3.0-only OR LicenseRef-PDFluent-Commercial"'), "demo-pdfluent")
    case("a package.json licence other than MIT is refused",
         edit(f"{js}/package.json", '"license": "MIT"', '"license": "SEE LICENSE IN LICENSE-OFFER"'),
         "js-pdfluent")
    case("a LICENSE that is not the MIT text is refused",
         edit(f"{py}/LICENSE", "MIT License", "GNU AFFERO GENERAL PUBLIC LICENSE"), "demo-pdfluent")

    def commercial_file(root: pathlib.Path) -> None:
        (root / js / "LICENSE-COMMERCIAL").write_text("PDFluent Commercial Licence\n")

    case("a LICENSE-COMMERCIAL next to an MIT package is refused", commercial_file, "js-pdfluent")
    case("a README naming the AGPL is refused",
         edit(f"{py}/README.md", "hosted API.", "hosted API. The engine is AGPL-3.0."), "demo-pdfluent")
    case("a README naming a commercial licence is refused",
         edit(f"{py}/README.md", "hosted API.", "hosted API. Or buy a commercial licence."), "demo-pdfluent")

    # Booking: every integration is on the licence map.
    case("an integration missing from the licence map is refused",
         edit("docs/licensing/boundary.toml",
              '[[package]]\nmanifest = "integrations/js-pdfluent/package.json"\nside = "ours"\n', ""),
         "js-pdfluent")

    # CI: every integration with tests is run by a workflow, directly or through a script it calls.
    case("a Python integration no workflow tests is refused",
         edit(".github/workflows/ci.yml", "pytest integrations/demo-pdfluent/tests -q", "true"),
         "demo-pdfluent")
    case("an npm integration whose test script no workflow calls is refused",
         edit(".github/workflows/ci.yml", "bash scripts/release/run_js_tests.sh", "true"),
         "js-pdfluent")
    case("a test line commented out in the shell does not count as a test run",
         edit(".github/workflows/ci.yml", "pytest integrations/demo-pdfluent/tests -q",
              "# pytest integrations/demo-pdfluent/tests -q"),
         "demo-pdfluent")

    def yaml_comment(root: pathlib.Path) -> None:
        edit(".github/workflows/ci.yml", "pytest integrations/demo-pdfluent/tests -q\n", "true\n")(root)
        edit(".github/workflows/ci.yml", "      - name: The integrations' own tests\n",
             "      # pytest integrations/demo-pdfluent/tests -q\n"
             "      - name: The integrations' own tests\n")(root)

    case("a path in a YAML comment does not count as a test run", yaml_comment, "demo-pdfluent")

    case("a workflow file that is not YAML is refused",
         edit(".github/workflows/ci.yml", "run: |", "run: cargo test --lib chooser::\n        x: |"),
         "not valid YAML")

    r = run(REPO)
    expect("the repository itself passes", r.returncode == 0, r.stdout + r.stderr)

    if ran < FLOOR_CASES:
        fails.append(f"only {ran} cases ran; the floor is {FLOOR_CASES}")
    if fails:
        print(f"\n{len(fails)} case(s) went the wrong way:", file=sys.stderr)
        for f in fails:
            print(f"  - {f}", file=sys.stderr)
        return 1
    print(f"\nall {ran} cases went the way they must")
    return 0


if __name__ == "__main__":
    sys.exit(main())
