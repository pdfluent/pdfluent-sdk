#!/usr/bin/env python3
# Copyright (c) 2026 Innovation Trigger B.V.
#
# Licensed under the MIT licence. See the LICENSE file in this repository --
# that file travels with the copy you received, which a URL does not.
"""Every integration package says what is true today, and is tested.

The Haystack maintainers closed our listing proposal on 18-12-2026. The package
page said the hosted API was "not generally available yet" weeks after it
launched, the licence it described disagreed with the engine's, and nothing an
outsider could see ran the tests. Each of those was a sentence or a missing
line that no check read. This guard reads them, for every package directory
under `integrations/` (a directory with a `pyproject.toml` or `package.json`;
`integrations/marketplaces` holds listings, not packages):

1. The README says nothing pre-release about availability ("not generally
   available", "early access", "after release", "coming soon", "not yet
   available"). Such a sentence goes stale the day the thing ships, and the
   registry keeps the stale copy until the next release.
2. The engine floor is at least 1.6.0, the first engine released under MIT:
   `pdfluent>=1.6.0` wherever a `pyproject.toml` names `pdfluent`, and
   `^1.6.0` or `>=1.6.0` for `@pdfluent/node` in a `package.json`. A lower
   floor lets pip or npm resolve an engine published under other terms.
3. The package is on the licence map, `docs/licensing/boundary.toml`, as a
   `[[package]]` manifest. That is what puts it under `license_boundary.py`.
4. If it has a `tests/` directory, a workflow runs them: one shell line of a
   `run:` block names `integrations/<package>` together with a test runner, or
   calls a script under `scripts/` that does. Comments, step names and YAML
   comments do not count; only the shell lines that run. A workflow file that
   is not valid YAML is reported, because GitHub runs none of it.
5. The package says one licence, MIT, the SDK's licence since 1.6.0: the
   manifest's `license` is `MIT`, `LICENSE` is the MIT text, no
   `LICENSE-COMMERCIAL` or `LICENSE-OFFER` ships with it, and the README names
   neither the AGPL nor a commercial licence.

Exit codes:
    0  every package passes
    1  at least one problem, each printed with the package it belongs to
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import tomllib

import yaml

MIN_ENGINE = (1, 6, 0)
NOT_PACKAGES = {"marketplaces"}
PRE_RELEASE = re.compile(
    r"not generally available|early access|after (?:the )?release|coming soon|not yet available",
    re.I,
)
TEST_RUNNER = re.compile(r"\b(?:pytest|npm (?:run )?test|npx vitest|vitest)\b|/tests/")
SCRIPT_REF = re.compile(r"(?:\.\./)*(scripts/[\w./-]+\.(?:sh|py))")
ENGINE_REQ = re.compile(r"^\s*pdfluent\s*(?:\[[^\]]*\])?\s*(?P<spec>[^;]*)", re.I)


def version(text: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", text)[:3])


def packages(root: pathlib.Path) -> list[pathlib.Path]:
    base = root / "integrations"
    if not base.is_dir():
        return []
    return sorted(d for d in base.iterdir()
                  if d.is_dir() and d.name not in NOT_PACKAGES
                  and ((d / "pyproject.toml").is_file() or (d / "package.json").is_file()))


def readme_problems(pkg: pathlib.Path) -> list[str]:
    readme = pkg / "README.md"
    if not readme.is_file():
        return []
    out = []
    for n, line in enumerate(readme.read_text(encoding="utf-8").splitlines(), 1):
        m = PRE_RELEASE.search(line)
        if m:
            out.append(f"README.md:{n} says {m.group(0)!r}; describe what is available today")
    return out


def python_floor_problems(pkg: pathlib.Path) -> list[str]:
    path = pkg / "pyproject.toml"
    if not path.is_file():
        return []
    project = tomllib.loads(path.read_text(encoding="utf-8")).get("project", {})
    reqs = list(project.get("dependencies", []))
    for extra in (project.get("optional-dependencies") or {}).values():
        reqs.extend(extra)
    out = []
    for req in reqs:
        m = ENGINE_REQ.match(req)
        if not m or req.strip().lower().startswith("pdfluent-"):
            continue
        floors = re.findall(r">=\s*([\d.]+)", m.group("spec"))
        if not floors or version(floors[0]) < MIN_ENGINE:
            out.append(f"pyproject.toml requires {req!r}; the engine floor must be >="
                       f"{'.'.join(map(str, MIN_ENGINE))}, the first MIT release")
    return out


def npm_floor_problems(pkg: pathlib.Path) -> list[str]:
    path = pkg / "package.json"
    if not path.is_file():
        return []
    manifest = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for field in ("dependencies", "peerDependencies", "optionalDependencies"):
        spec = (manifest.get(field) or {}).get("@pdfluent/node")
        if spec is None:
            continue
        m = re.fullmatch(r"\s*(?:\^|>=\s*)([\d.]+)\s*", spec)
        if not m or version(m.group(1)) < MIN_ENGINE:
            out.append(f"package.json {field} has '@pdfluent/node': {spec!r}; the engine floor "
                       f"must be ^{'.'.join(map(str, MIN_ENGINE))} or higher")
    return out


LICENCE = "MIT"
OTHER_LICENCE_FILES = ("LICENSE-COMMERCIAL", "LICENSE-OFFER")
OTHER_LICENCE_TEXT = re.compile(r"AGPL|commercial licen[cs]e|LicenseRef-", re.I)


def licence_problems(pkg: pathlib.Path) -> list[str]:
    out = []
    declared = []
    if (pkg / "pyproject.toml").is_file():
        project = tomllib.loads((pkg / "pyproject.toml").read_text(encoding="utf-8")).get("project", {})
        lic = project.get("license")
        declared.append(("pyproject.toml", lic.get("text") if isinstance(lic, dict) else lic))
    if (pkg / "package.json").is_file():
        declared.append(("package.json", json.loads((pkg / "package.json").read_text(encoding="utf-8")).get("license")))
    for where, lic in declared:
        if lic != LICENCE:
            out.append(f"{where} declares licence {lic!r}; every integration is {LICENCE!r}, like the SDK")
    lic_file = pkg / "LICENSE"
    first = next((l.strip() for l in lic_file.read_text(encoding="utf-8").splitlines() if l.strip()), "") \
        if lic_file.is_file() else ""
    if first != "MIT License":
        out.append("LICENSE is missing or is not the MIT text (its first line must be 'MIT License')")
    for name in OTHER_LICENCE_FILES:
        if (pkg / name).exists():
            out.append(f"{name} ships with the package; an MIT package carries no other licence")
    readme = pkg / "README.md"
    if readme.is_file():
        for n, line in enumerate(readme.read_text(encoding="utf-8").splitlines(), 1):
            m = OTHER_LICENCE_TEXT.search(line)
            if m:
                out.append(f"README.md:{n} names {m.group(0)!r}; the package and the SDK are MIT")
    return out


def booked_manifests(root: pathlib.Path) -> set[str]:
    path = root / "docs" / "licensing" / "boundary.toml"
    if not path.is_file():
        return set()
    return {row.get("manifest", "") for row in tomllib.loads(path.read_text(encoding="utf-8")).get("package", [])}


def shell_lines(text: str) -> str:
    """The lines a shell would run: comments and blank lines dropped."""
    return "\n".join(line for line in text.splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))


def test_runs(root: pathlib.Path, problems: list[str]) -> list[str]:
    """What runs, as units a test run has to fit in one of.

    Each shell line of a workflow step's `run:` is a unit, because a run block
    that installs one package and tests another must not count for both. Each
    script under `scripts/` that such a line calls is one unit as a whole: a
    script that changes into the package directory and then runs `npm test`
    tests that package. A workflow file YAML cannot read runs nothing, and is
    reported.
    """
    lines: list[str] = []
    for wf in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        try:
            doc = yaml.safe_load(wf.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as err:
            mark = getattr(err, "problem_mark", None)
            where = f" (line {mark.line + 1})" if mark else ""
            problems.append(f".github/workflows/{wf.name} is not valid YAML{where}; "
                            "GitHub runs none of it")
            continue
        for job in (doc.get("jobs") or {}).values():
            for step in (job or {}).get("steps") or []:
                run = (step or {}).get("run")
                if isinstance(run, str):
                    lines.extend(shell_lines(run).splitlines())
    units = list(lines)
    for ref in sorted({ref for line in lines for ref in SCRIPT_REF.findall(line)}):
        script = root / ref
        if script.is_file():
            units.append(shell_lines(script.read_text(encoding="utf-8")))
    return units


def ci_problems(pkg: pathlib.Path, units: list[str]) -> list[str]:
    if not (pkg / "tests").is_dir():
        return []
    name = f"integrations/{pkg.name}"
    pattern = re.compile(re.escape(name) + r"(?![\w-])")
    if any(pattern.search(u) and TEST_RUNNER.search(u) for u in units):
        return []
    return [f"has tests/ and no workflow runs them (no `run:` line or called script names {name} with a test runner)"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parents[2])
    root = parser.parse_args().root.resolve()

    pkgs = packages(root)
    booked = booked_manifests(root)
    problems: list[str] = []
    units = test_runs(root, problems)
    for pkg in pkgs:
        found = (readme_problems(pkg) + python_floor_problems(pkg) + npm_floor_problems(pkg)
                 + licence_problems(pkg))
        manifests = [f"integrations/{pkg.name}/{m}" for m in ("pyproject.toml", "package.json")
                     if (pkg / m).is_file()]
        if not any(m in booked for m in manifests):
            found.append("is not on the licence map: add its manifest as a [[package]] "
                         "row in docs/licensing/boundary.toml")
        found += ci_problems(pkg, units)
        problems += [f"integrations/{pkg.name}: {p}" for p in found]

    if problems:
        print(f"[integrations] {len(problems)} problem(s):", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"[integrations] {len(pkgs)} package(s) say what is true today and are tested in CI")
    return 0


if __name__ == "__main__":
    sys.exit(main())
