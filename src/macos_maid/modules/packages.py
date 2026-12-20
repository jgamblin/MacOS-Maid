"""Outdated package reporting for global npm packages and Mac App Store apps.

Reports outdated counts using each tool's own built-in command, so there is no
extra dependency. Each source only runs when its tool is found on PATH.
"""

from __future__ import annotations

import json
import shutil
import subprocess

from macos_maid.modules.base import AuditResult, CleanResult, Module, ScanResult


class PackagesModule(Module):
    """Report and optionally upgrade outdated global npm packages and App Store apps.

    - npm: ``npm outdated -g --json``, upgraded with ``npm update -g``
    - Mac App Store: ``mas outdated``, upgraded with ``mas upgrade``
    """

    name = "packages"
    category = "dev"
    requires_sudo = False

    def __init__(
        self,
        npm: bool = True,
        mas: bool = True,
        upgrade: bool = False,
    ) -> None:
        """Initialize the packages module.

        Args:
            npm: Report outdated global npm packages (default: True)
            mas: Report outdated Mac App Store apps (default: True)
            upgrade: Upgrade outdated packages on clean (default: False, installs new software)
        """
        self.npm = npm
        self.mas = mas
        self.upgrade = upgrade

    def _is_installed(self, tool: str) -> bool:
        """Check if a tool is on PATH."""
        return shutil.which(tool) is not None

    def _run(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        """Run a command without raising on a non-zero exit code."""
        return subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )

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

    def _sources(self) -> list[str]:
        """Return the enabled tools that are installed."""
        sources = []
        if self.npm and self._is_installed("npm"):
            sources.append("npm")
        if self.mas and self._is_installed("mas"):
            sources.append("mas")
        return sources

    def _outdated_count(self, tool: str) -> int:
        if tool == "npm":
            return self._get_npm_outdated_count()
        return self._get_mas_outdated_count()

    def scan(self) -> ScanResult:
        """Preview outdated package counts (dry-run)."""
        items = []
        for tool in self._sources():
            count = self._outdated_count(tool)
            if count > 0:
                if tool == "npm":
                    noun = "global package" if count == 1 else "global packages"
                else:
                    noun = "App Store app" if count == 1 else "App Store apps"
                items.append(f"{tool}: {count} outdated {noun}")

        return ScanResult(items=items, bytes_reclaimable=0, requires_sudo=False)

    def clean(self) -> CleanResult:
        """Upgrade outdated packages when ``upgrade`` is enabled."""
        if not self.upgrade:
            return CleanResult.empty()

        items_cleaned = []
        errors = []
        commands = {
            "npm": ("npm", "update", "-g"),
            "mas": ("mas", "upgrade"),
        }

        for tool in self._sources():
            if self._outdated_count(tool) == 0:
                continue
            command = commands[tool]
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
