"""Check that release-please keeps manifest.json, sonar-project.properties and its manifest in step.

release-please's generic updater only finds Sonar's version inside its start/end marker
block, and manifest.json is bumped separately by jsonpath. Losing a marker or an
extra-files entry lets a release succeed while the files drift apart.
"""

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
MANIFEST_PATH = REPO_ROOT / "custom_components" / "delta_m_series" / "manifest.json"
SONAR_PATH = REPO_ROOT / "sonar-project.properties"
RP_MANIFEST_PATH = REPO_ROOT / ".release-please-manifest.json"
RP_CONFIG_PATH = REPO_ROOT / "release-please-config.json"

# A properties value runs to end of line, so the markers have to bracket the line
# rather than trail it. Anything between them is what release-please rewrites.
SONAR_VERSION_BLOCK = re.compile(
    r"^# x-release-please-start-version\nsonar\.projectVersion=(\S+)\n# x-release-please-end$",
    re.MULTILINE,
)


def test_sonar_version_sits_inside_a_release_please_block() -> None:
    """A trailing marker would be read as part of the value, so the block form is the only safe one."""
    text = SONAR_PATH.read_text(encoding="utf-8")
    assert SONAR_VERSION_BLOCK.search(text), (
        "sonar.projectVersion is not bracketed by x-release-please-start-version and "
        "x-release-please-end; releases will stop bumping it, or bake the marker into the value"
    )


def test_manifest_sonar_and_release_please_manifest_carry_one_version() -> None:
    """All three files carry one version, so a half-applied release bump fails here."""
    match = SONAR_VERSION_BLOCK.search(SONAR_PATH.read_text(encoding="utf-8"))
    assert match, "sonar.projectVersion block not found; see the block test"
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    recorded = json.loads(RP_MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["version"] == match.group(1) == recorded["."]


def test_release_please_bumps_both_manifest_json_and_sonar() -> None:
    """A dropped extra-files entry would leave a file behind while the rest bump on."""
    config = json.loads(RP_CONFIG_PATH.read_text(encoding="utf-8"))
    extra_files = config["packages"]["."]["extra-files"]
    assert {
        "type": "json",
        "path": "custom_components/delta_m_series/manifest.json",
        "jsonpath": "$.version",
    } in extra_files
    assert {"type": "generic", "path": "sonar-project.properties"} in extra_files
