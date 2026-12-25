import re
from pathlib import Path


def test_release_actions_are_pinned_to_full_commit_hashes():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    action_refs = re.findall(r"^\s*uses:\s*([^\s#]+)", workflow, re.MULTILINE)

    assert action_refs
    assert all(re.fullmatch(r"[^@]+@[0-9a-f]{40}", ref) for ref in action_refs)


def test_release_requires_tests_and_coverage_gate():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")

    assert "needs: [check-commit-message, tests]" in workflow
    assert "--cov-fail-under=95" in workflow


def test_release_passes_commit_message_as_data_and_checks_version():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    assert workflow.count("${{ github.event.head_commit.message }}") == 1
    assert "COMMIT_MESSAGE: ${{ github.event.head_commit.message }}" in workflow
    assert 'grep -Fxq "$CONFIG_VERSION" <<< "$MESSAGE_VERSIONS"' in workflow
    assert "(?<![[:alnum:].+-])" in workflow
    assert "(?![[:alnum:].+-])" in workflow
    assert "grep -qE '(\\.py$|^pyproject\\.toml$)' <<< \"$CHANGED_FILES\"" in workflow
    assert "permissions:\n  contents: read" in workflow


def test_release_verifies_tag_commit_after_successful_build():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    assert workflow.index("- name: Build EXE") < workflow.index(
        "- name: Verify or create release tag"
    )
    assert workflow.index("- name: Verify or create release tag") < workflow.index(
        "- name: Create or Update Release"
    )
    assert '$tagCommit = git rev-parse "$tag^{commit}"' in workflow
    assert "$tagCommit -ne $env:GITHUB_SHA" in workflow
    assert "git tag $env:RELEASE_VERSION $env:GITHUB_SHA" in workflow


def test_release_installs_project_and_bundles_metadata():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    makefile = Path("Makefile").read_text(encoding="utf-8")

    assert "tomllib.load" in workflow
    version_check = workflow.split("  tests:", 1)[0]
    assert "setup-python@" not in version_check
    assert "CONFIG_VERSION=$(python3 -c" in version_check
    assert "version=$CONFIG_VERSION" in workflow
    assert 'pip install -e ".[test]"' in workflow
    assert 'pip install ".[build]"' in workflow
    for build in (workflow, makefile):
        assert "--onefile" in build
        assert "--uac-admin" in build
        assert "--copy-metadata pc-cleaner" in build
        assert '--add-data "src/cleanup_targets.json;src"' in build
