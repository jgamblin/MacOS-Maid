# tests/modules/test_packages.py
"""Tests for the outdated packages module (global npm and Mac App Store)."""

import json
import subprocess
from unittest.mock import patch

import pytest

from macos_maid.modules.base import AuditResult, CleanResult, ScanResult
from macos_maid.modules.packages import PackagesModule


def _proc(stdout: str = "", returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


NPM_OUTDATED = json.dumps(
    {
        "typescript": {"current": "5.4.0", "wanted": "5.7.2", "latest": "5.7.2"},
        "pnpm": {"current": "8.15.0", "wanted": "9.15.0", "latest": "9.15.0"},
    }
)

# Real ``gem outdated`` output shape (macOS 27.3, RubyGems 3.0.3.1)
GEM_OUTDATED = "bundler (1.17.2 < 4.1.2)\nrake (12.3.3 < 13.4.2)\nrexml (3.4.2 < 3.4.9)\n"

# Real ``uv tool list --outdated`` output shape (uv 0.12.10)
UV_OUTDATED = (
    "cowsay v5.0 [latest: 6.1]\n- cowsay\npyfiglet v0.8.post1 [latest: 1.0.4]\n- pyfiglet\n"
)

MAS_OUTDATED = (
    "497799835 Xcode (15.0 -> 15.1)\n"
    "409183694 Keynote (13.1 -> 14.0)\n"
    "1333542190 1Password 7 (7.9.10 -> 7.9.11)\n"
)


@pytest.fixture
def module():
    return PackagesModule()


def test_packages_metadata(module):
    assert module.name == "packages"
    assert module.category == "dev"
    assert module.requires_sudo is False


def test_defaults(module):
    assert module.npm is True
    assert module.mas is True
    assert module.gem is True
    assert module.uv is True
    assert module.upgrade is False


def test_npm_outdated_count_parses_json_despite_exit_code_1(module):
    """npm outdated exits 1 when packages are outdated; the count must still work."""
    with patch.object(module, "_run", return_value=_proc(NPM_OUTDATED, returncode=1)) as run:
        assert module._get_npm_outdated_count() == 2
        run.assert_called_once_with("npm", "outdated", "-g", "--json")


@pytest.mark.parametrize("stdout", ["", "{}", "not json", '{"error": {"code": "E404"}}', "[]"])
def test_npm_outdated_count_zero_on_empty_or_bad_output(module, stdout):
    with patch.object(module, "_run", return_value=_proc(stdout)):
        assert module._get_npm_outdated_count() == 0


def test_npm_outdated_count_zero_on_timeout(module):
    with patch.object(module, "_run", side_effect=subprocess.TimeoutExpired("npm", 120)):
        assert module._get_npm_outdated_count() == 0


def test_mas_outdated_count(module):
    with patch.object(module, "_run", return_value=_proc(MAS_OUTDATED)) as run:
        assert module._get_mas_outdated_count() == 3
        run.assert_called_once_with("mas", "outdated")


def test_mas_outdated_count_ignores_warning_lines(module):
    stdout = "Warning: Not signed in\n497799835 Xcode (15.0 -> 15.1)\n"
    with patch.object(module, "_run", return_value=_proc(stdout)):
        assert module._get_mas_outdated_count() == 1


def test_mas_outdated_count_zero_on_failure(module):
    with patch.object(module, "_run", return_value=_proc(MAS_OUTDATED, returncode=1)):
        assert module._get_mas_outdated_count() == 0


def test_gem_outdated_count(module):
    with patch.object(module, "_run", return_value=_proc(GEM_OUTDATED)) as run:
        assert module._get_gem_outdated_count() == 3
        run.assert_called_once_with("gem", "outdated")


def test_gem_outdated_count_ignores_other_lines(module):
    stdout = "WARNING:  You don't have /x/bin in your PATH\nrake (12.3.3 < 13.4.2)\n"
    with patch.object(module, "_run", return_value=_proc(stdout)):
        assert module._get_gem_outdated_count() == 1


def test_gem_outdated_count_zero_on_failure(module):
    with patch.object(module, "_run", return_value=_proc(GEM_OUTDATED, returncode=1)):
        assert module._get_gem_outdated_count() == 0


def test_uv_outdated_count_skips_executable_lines(module):
    with patch.object(module, "_run", return_value=_proc(UV_OUTDATED)) as run:
        assert module._get_uv_outdated_count() == 2
        run.assert_called_once_with("uv", "tool", "list", "--outdated")


def test_uv_outdated_count_zero_when_up_to_date(module):
    with patch.object(module, "_run", return_value=_proc("")):
        assert module._get_uv_outdated_count() == 0


def test_uv_outdated_count_zero_on_timeout(module):
    with patch.object(module, "_run", side_effect=subprocess.TimeoutExpired("uv", 120)):
        assert module._get_uv_outdated_count() == 0


@pytest.mark.parametrize(
    ("which", "realpath", "expected"),
    [
        ("/usr/bin/gem", "/usr/bin/gem", True),
        ("/opt/homebrew/opt/ruby/bin/gem", "/opt/homebrew/Cellar/ruby/3.4/bin/gem", False),
        ("/Users/me/.rbenv/shims/gem", "/Users/me/.rbenv/shims/gem", False),
        (None, None, False),
    ],
)
def test_is_system_gem(module, which, realpath, expected):
    with (
        patch("macos_maid.modules.packages.shutil.which", return_value=which),
        patch("macos_maid.modules.packages.os.path.realpath", return_value=realpath),
    ):
        assert module._is_system_gem() is expected


def test_scan_skips_system_ruby_gems():
    module = PackagesModule(npm=False, mas=False, uv=False)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_is_system_gem", return_value=True),
        patch.object(module, "_get_gem_outdated_count") as gem_count,
    ):
        result = module.scan()

    assert result.items == []
    gem_count.assert_not_called()


def test_scan_reports_all_four_sources():
    module = PackagesModule()
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_is_system_gem", return_value=False),
        patch.object(module, "_get_npm_outdated_count", return_value=2),
        patch.object(module, "_get_mas_outdated_count", return_value=3),
        patch.object(module, "_get_gem_outdated_count", return_value=1),
        patch.object(module, "_get_uv_outdated_count", return_value=4),
    ):
        result = module.scan()

    assert result.items == [
        "npm: 2 outdated global packages",
        "mas: 3 outdated App Store apps",
        "gem: 1 outdated gem",
        "uv: 4 outdated uv tools",
    ]


def test_clean_upgrades_gem_and_uv():
    module = PackagesModule(npm=False, mas=False, upgrade=True)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_is_system_gem", return_value=False),
        patch.object(module, "_get_gem_outdated_count", return_value=3),
        patch.object(module, "_get_uv_outdated_count", return_value=1),
        patch.object(module, "_run", return_value=_proc()) as run,
    ):
        result = module.clean()

    assert result.items_cleaned == ["gem update", "uv tool upgrade --all"]
    assert result.errors == []
    run.assert_any_call("gem", "update", timeout=600)
    run.assert_any_call("uv", "tool", "upgrade", "--all", timeout=600)


def test_scan_reports_both_sources():
    module = PackagesModule(gem=False, uv=False)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_get_npm_outdated_count", return_value=2),
        patch.object(module, "_get_mas_outdated_count", return_value=3),
    ):
        result = module.scan()

    assert isinstance(result, ScanResult)
    assert result.items == ["npm: 2 outdated global packages", "mas: 3 outdated App Store apps"]
    assert result.bytes_reclaimable == 0
    assert result.requires_sudo is False


def test_scan_uses_singular_for_one():
    module = PackagesModule(gem=False, uv=False)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_get_npm_outdated_count", return_value=1),
        patch.object(module, "_get_mas_outdated_count", return_value=1),
    ):
        result = module.scan()

    assert result.items == ["npm: 1 outdated global package", "mas: 1 outdated App Store app"]


def test_scan_skips_tools_not_installed(module):
    with (
        patch.object(module, "_is_installed", side_effect=lambda tool: tool == "npm"),
        patch.object(module, "_get_npm_outdated_count", return_value=4),
        patch.object(module, "_get_mas_outdated_count") as mas_count,
    ):
        result = module.scan()

    assert result.items == ["npm: 4 outdated global packages"]
    mas_count.assert_not_called()


def test_scan_respects_disabled_sources():
    module = PackagesModule(npm=False, mas=True, gem=False, uv=False)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_get_npm_outdated_count") as npm_count,
        patch.object(module, "_get_mas_outdated_count", return_value=0),
    ):
        result = module.scan()

    assert result.items == []
    npm_count.assert_not_called()


def test_scan_empty_when_nothing_installed(module):
    with patch.object(module, "_is_installed", return_value=False):
        assert module.scan() == ScanResult.empty()


def test_clean_default_does_nothing(module):
    """upgrade defaults to False, so clean() must not run anything."""
    with patch.object(module, "_run") as run:
        result = module.clean()

    assert result == CleanResult.empty()
    run.assert_not_called()


def test_clean_upgrades_outdated_sources():
    module = PackagesModule(gem=False, uv=False, upgrade=True)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_get_npm_outdated_count", return_value=2),
        patch.object(module, "_get_mas_outdated_count", return_value=1),
        patch.object(module, "_run", return_value=_proc()) as run,
    ):
        result = module.clean()

    assert result.items_cleaned == ["npm update -g", "mas upgrade"]
    assert result.errors == []
    run.assert_any_call("npm", "update", "-g", timeout=600)
    run.assert_any_call("mas", "upgrade", timeout=600)


def test_clean_skips_up_to_date_sources():
    module = PackagesModule(gem=False, uv=False, upgrade=True)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_get_npm_outdated_count", return_value=0),
        patch.object(module, "_get_mas_outdated_count", return_value=0),
        patch.object(module, "_run") as run,
    ):
        result = module.clean()

    assert result.items_cleaned == []
    run.assert_not_called()


def test_clean_records_upgrade_failure():
    module = PackagesModule(npm=False, gem=False, uv=False, upgrade=True)
    with (
        patch.object(module, "_is_installed", return_value=True),
        patch.object(module, "_get_mas_outdated_count", return_value=1),
        patch.object(module, "_run", return_value=_proc(returncode=1, stderr="not signed in")),
    ):
        result = module.clean()

    assert result.items_cleaned == []
    assert result.errors == ["mas upgrade failed: not signed in"]


def test_audit_returns_empty(module):
    result = module.audit()
    assert isinstance(result, AuditResult)
    assert result.status == "pass"
    assert result.findings == []


def test_config_reaches_module():
    from macos_maid.config import DEFAULT_CONFIG, MaidConfig, _deep_merge
    from macos_maid.modules import get_all_modules

    cfg = MaidConfig(
        _deep_merge(DEFAULT_CONFIG, {"packages": {"upgrade": True, "mas": False, "gem": False}})
    )
    mods = [m for m in get_all_modules(cfg) if isinstance(m, PackagesModule)]

    assert len(mods) == 1
    assert mods[0].upgrade is True
    assert mods[0].mas is False
    assert mods[0].npm is True
    assert mods[0].gem is False
    assert mods[0].uv is True
