"""Outdated package reporting for global npm, Mac App Store, RubyGems and uv tools.

Reports outdated counts using each tool's own built-in command, so there is no
extra dependency. Each source only runs when its tool is found on PATH.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

from macos_maid.modules.base import AuditResult, CleanResult, Module, ScanResult

# Paths of the Ruby that ships with macOS. Its gems are bundled defaults that
# need sudo to update, so they are not reported.
_SYSTEM_RUBY_PREFIXES = ("/usr/bin/", "/System/")

# ``gem outdated`` line, e.g. ``rake (12.3.3 < 13.4.2)``
_GEM_OUTDATED_LINE = re.compile(r"^\S+ \(.+ < .+\)$")

# ``uv tool list --outdated`` tool line, e.g. ``ruff v0.5.0 [latest: 0.9.1]``.
# Each tool line is followed by ``- <executable>`` lines, which are not counted.
_UV_OUTDATED_LINE = re.compile(r"^\S+ v\S+ \[latest: .+\]$")

_NOUNS = {
    "npm": ("global package", "global packages"),
    "mas": ("App Store app", "App Store apps"),
    "gem": ("gem", "gems"),
    "uv": ("uv tool", "uv tools"),
}

_UPGRADE_COMMANDS = {
    "npm": ("npm", "update", "-g"),
    "mas": ("mas", "upgrade"),
    "gem": ("gem", "update"),
    "uv": ("uv", "tool", "upgrade", "--all"),
}


class PackagesModule(Module):
    """Report and optionally upgrade outdated packages outside Homebrew.

    - npm: ``npm outdated -g --json``, upgraded with ``npm update -g``
    - Mac App Store: ``mas outdated``, upgraded with ``mas upgrade``
    - RubyGems: ``gem outdated``, upgraded with ``gem update`` (skipped for the
      system Ruby in /usr/bin)
    - uv tools: ``uv tool list --outdated``, upgraded with ``uv tool upgrade --all``
    """

    name = "packages"
    category = "dev"
    requires_sudo = False

    def __init__(
        self,
        npm: bool = True,
        mas: bool = True,
        gem: bool = True,
        uv: bool = True,
        upgrade: bool = False,
    ) -> None:
        """Initialize the packages module.

        Args:
            npm: Report outdated global npm packages (default: True)
            mas: Report outdated Mac App Store apps (default: True)
            gem: Report outdated gems of a user-installed Ruby (default: True)
            uv: Report outdated uv tools (default: True)
            upgrade: Upgrade outdated packages on clean (default: False, installs new software)
        """
        self.npm = npm
        self.mas = mas
        self.gem = gem
        self.uv = uv
        self.upgrade = upgrade

    def _is_installed(self, tool: str) -> bool:
        """Check if a tool is on PATH."""
        return shutil.which(tool) is not None

    def _is_system_gem(self) -> bool:
        """Check if ``gem`` on PATH belongs to the Ruby that ships with macOS."""
        path = shutil.which("gem")
        if path is None:
            return False
        real = os.path.realpath(path)
        return any(p.startswith(_SYSTEM_RUBY_PREFIXES) for p in (path, real))

    def _run(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        """Run a command without raising on a non-zero exit code."""
        return subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )

    def _count_matching_lines(self, pattern: re.Pattern[str], *command: str) -> int:
        """Run a command and count stdout lines matching ``pattern``; 0 on failure."""
        try:
            result = self._run(*command)
        except (OSError, subprocess.TimeoutExpired):
            return 0
        if result.returncode != 0:
            return 0
        return sum(1 for line in result.stdout.splitlines() if pattern.match(line.strip()))

    def _get_npm_outdated_count(self) -> int:
        """Count outdated global npm packages.

        ``npm outdated`` exits 1 when anything is outdated, so the exit code is
        ignored and stdout is parsed instead.
        """
        try:
            result = self._run("npm", "outdated", "-g", "--json")
            output = result.stdout.strip()
            if not output:
                return 0
            data = json.loads(output)
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return 0
        if not isinstance(data, dict) or "error" in data:
            return 0
        return len(data)

    def _get_mas_outdated_count(self) -> int:
        """Count outdated Mac App Store apps.

        Each outdated app is one line that starts with its numeric App Store id,
        e.g. ``497799835 Xcode (15.0 -> 15.1)``. Other lines (warnings) are ignored.
        """
        try:
            result = self._run("mas", "outdated")
        except (OSError, subprocess.TimeoutExpired):
            return 0
        if result.returncode != 0:
            return 0
        lines = result.stdout.strip().splitlines()
        return sum(1 for line in lines if line.strip().split(" ", 1)[0].isdigit())

    def _get_gem_outdated_count(self) -> int:
        """Count outdated gems, one ``name (current < latest)`` line each."""
        return self._count_matching_lines(_GEM_OUTDATED_LINE, "gem", "outdated")

    def _get_uv_outdated_count(self) -> int:
        """Count outdated uv tools, one ``name vX [latest: Y]`` line each."""
        return self._count_matching_lines(_UV_OUTDATED_LINE, "uv", "tool", "list", "--outdated")

    def _sources(self) -> list[str]:
        """Return the enabled tools that are installed."""
        sources = []
        if self.npm and self._is_installed("npm"):
            sources.append("npm")
        if self.mas and self._is_installed("mas"):
            sources.append("mas")
        if self.gem and self._is_installed("gem") and not self._is_system_gem():
            sources.append("gem")
        if self.uv and self._is_installed("uv"):
            sources.append("uv")
        return sources

    def _outdated_count(self, tool: str) -> int:
        counters = {
            "npm": self._get_npm_outdated_count,
            "mas": self._get_mas_outdated_count,
            "gem": self._get_gem_outdated_count,
            "uv": self._get_uv_outdated_count,
        }
        return counters[tool]()

    def scan(self) -> ScanResult:
        """Preview outdated package counts (dry-run)."""
        items = []
        for tool in self._sources():
            count = self._outdated_count(tool)
            if count > 0:
                singular, plural = _NOUNS[tool]
                noun = singular if count == 1 else plural
                items.append(f"{tool}: {count} outdated {noun}")

        return ScanResult(items=items, bytes_reclaimable=0, requires_sudo=False)

    def clean(self) -> CleanResult:
        """Upgrade outdated packages when ``upgrade`` is enabled."""
        if not self.upgrade:
            return CleanResult.empty()

        items_cleaned = []
        errors = []

        for tool in self._sources():
            if self._outdated_count(tool) == 0:
                continue
            command = _UPGRADE_COMMANDS[tool]
            try:
                result = self._run(*command, timeout=600)
            except (OSError, subprocess.TimeoutExpired) as e:
                errors.append(f"{' '.join(command)} failed: {e}")
                continue
            if result.returncode != 0:
                detail = result.stderr.strip() or f"exit code {result.returncode}"
                errors.append(f"{' '.join(command)} failed: {detail}")
            else:
                items_cleaned.append(" ".join(command))

        return CleanResult(items_cleaned=items_cleaned, bytes_reclaimed=0, errors=errors)

    def audit(self) -> AuditResult:
        """No security checks for package updates."""
        return AuditResult.empty()
