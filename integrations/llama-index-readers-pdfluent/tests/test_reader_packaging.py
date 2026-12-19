# Copyright (c) 2026 Innovation Trigger B.V.
#
# Licensed under the MIT licence. See the LICENSE file in this repository --
# that file travels with the copy you received, which a URL does not.
"""The metadata and README the PyPI page renders for llama-index-readers-pdfluent.

Every test pins one thing a published page must carry: the name and version,
the MIT licence and its file, the classifiers, the docs and pricing URLs,
the Python floor, the dependency pins, and a README with an install command,
a ten-line example per mode and a licence section. Each test reads only this
package directory and needs nothing installed, so it also runs where the
`pdfluent` release the reader wraps is not available yet.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
import tomllib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
# The licence expression has one source: the engine binding manifest.
ENGINE_LICENCE = tomllib.loads(
    (ROOT.parents[1] / "crates" / "pdf-python" / "Cargo.toml").read_text(encoding="utf-8")
)["package"]["license"]
README = (ROOT / "README.md").read_text(encoding="utf-8")

PRICING = "https://pdfluent.com/sdk/pricing"


def test_metadata_names_the_package_and_its_readme():
    assert PROJECT["name"] == "llama-index-readers-pdfluent"
    assert PROJECT["version"] == "0.3.0"
    assert PROJECT["description"].strip()
    assert PROJECT["readme"] == "README.md"
    assert PROJECT["authors"] == [
        {"name": "Innovation Trigger B.V.", "email": "team@pdfluent.com"}
    ]


def test_licence_is_mit_and_its_file_ships():
    assert PROJECT["license"] == ENGINE_LICENCE
    assert PROJECT["license-files"] == ["LICENSE"]
    for name in PROJECT["license-files"]:
        assert (ROOT / name).is_file()


def test_classifiers_cover_status_audience_platform_and_python():
    classifiers = PROJECT["classifiers"]
    assert "Development Status :: 4 - Beta" in classifiers
    assert "Intended Audience :: Developers" in classifiers
    assert "Operating System :: OS Independent" in classifiers
    assert "Programming Language :: Python :: 3" in classifiers
    for minor in ("3.9", "3.10", "3.11", "3.12"):
        assert f"Programming Language :: Python :: {minor}" in classifiers
    assert "Topic :: Scientific/Engineering :: Artificial Intelligence" in classifiers


def test_urls_point_at_docs_pricing_support_and_repository():
    urls = PROJECT["urls"]
    assert urls["Homepage"] == "https://pdfluent.com"
    assert urls["Documentation"] == "https://pdfluent.com/docs"
    assert urls["Pricing"] == PRICING
    assert urls["Repository"] == "https://github.com/pdfluent/pdfluent-sdk"
    assert urls["Bug Tracker"] == "https://github.com/pdfluent/pdfluent-sdk/issues"


def test_python_floor_keywords_and_dependency_pins():
    assert PROJECT["requires-python"] == ">=3.9"
    assert "pdfluent" in PROJECT["keywords"]
    assert "pdfluent>=1.6.0" in PROJECT["dependencies"]
    assert "llama-index-core>=0.12" in PROJECT["dependencies"]


def test_readme_has_install_and_the_mit_licence():
    assert "## Install" in README
    assert "pip install llama-index-readers-pdfluent" in README
    assert "## Licence" in README
    assert "MIT" in README


def _section(heading: str) -> str:
    """The README text under one heading, up to the next heading."""
    body = README.split(f"{heading}\n", 1)[1]
    return re.split(r"\n#{2,3} ", body, maxsplit=1)[0]


def _example(heading: str) -> list[str]:
    """The lines of the first fenced python example under a heading."""
    match = re.search(r"```python\n(.*?)```", _section(heading), re.S)
    assert match is not None, f"no python example under {heading}"
    return match.group(1).splitlines()


def test_quick_start_is_three_lines_and_names_the_entry_point():
    lines = _example("## Quick start")
    assert len([line for line in lines if line.strip()]) == 3
    assert 'PDFluentReader().load_data("report.pdf")' in "\n".join(lines)


def test_each_mode_has_a_short_example():
    for heading, needle in (
        ("### Markdown mode", 'mode="markdown"'),
        ("### Document mode", 'mode="document"'),
    ):
        lines = _example(heading)
        assert 0 < len(lines) <= 10, heading
        assert needle in "\n".join(lines), heading
    assert 0 < len(_example("### Blocks mode")) <= 10


def test_readme_documents_the_1_2_options():
    for option in ("quality", "model_dir", "table_model_dir", "pages", "hierarchical"):
        assert f"`{option}`" in README or f"`{option}=" in README
    assert '"balanced"' in README


def test_the_readme_links_to_the_public_benchmark_and_claims_no_numbers():
    assert "[pdfluent-bench](https://github.com/pdfluent/pdfluent-bench)" in README
    assert "CLAIMS.md" in README
    # No measurement of any kind in a package README: a percentage, a
    # multiplier ("3x") or a comparative needs a CLAIMS.md ID and the copy
    # review before it ships.
    assert re.search(r"\d\s*%|\b\d+(\.\d+)?\s*x\b|\bfaster\b|\bbest\b", README) is None


def test_the_licence_expression_equals_the_pdfluent_package_it_wraps():
    # One expression across the family, so a later switch is one line per
    # manifest and nothing else to rewrite. The engine manifest is read when
    # this runs from the repository; the sdist does not carry it, and then
    # the run says so on stderr instead of passing in silence.
    engine = ROOT.parents[1] / "crates" / "pdf-python" / "pyproject.toml"
    if not engine.is_file():
        print("SKIPPED (not a pass): crates/pdf-python/pyproject.toml is not here", file=sys.stderr)
        pytest.skip("engine manifest not in this checkout")
    wrapped = tomllib.loads(engine.read_text(encoding="utf-8"))["project"]
    assert PROJECT["license"] == wrapped["license"]
    assert PROJECT["license-files"] == ["LICENSE"]


def test_the_example_notebook_is_valid_and_carries_no_outputs_or_secrets():
    notebooks = sorted((ROOT / "examples").glob("*.ipynb"))
    assert len(notebooks) == 1
    nb = json.loads(notebooks[0].read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    code = [c for c in nb["cells"] if c["cell_type"] == "code"]
    assert code
    assert all(c["outputs"] == [] for c in code)
    text = "".join("".join(c["source"]) for c in nb["cells"])
    assert "api_key" not in text.lower()
    assert "OPENAI" not in text


def test_published_files_name_no_internal_tracker():
    # Written as two halves so this file itself never carries the term it
    # forbids; it ships in the sdist like every other test.
    tracker = "pdfluent-" + "internal"
    for text in (README, (ROOT / "pyproject.toml").read_text(encoding="utf-8")):
        assert tracker not in text
        assert re.search(r"(?<![\w/])#\d{3,4}\b", text) is None
