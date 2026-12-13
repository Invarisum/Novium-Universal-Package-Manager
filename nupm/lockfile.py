"""Cryptographic and deterministic lockfile (novium.lock.json) for NUPM.

v1.0 makes the lockfile *byte-reproducible* and self-verifying:

* ``contentHash`` — a sha256 over the resolved pins only (package name, version,
  kind, source, checksum, dependencies, options). It deliberately **excludes**
  the wall-clock ``generatedAt`` timestamp and the host markers, so two installs
  of an unchanged project produce identical pins and an identical hash.
* **Deterministic by default** — :meth:`Lockfile.save` omits the wall-clock
  ``generatedAt`` unless a timestamp is explicitly requested (``generatedAt``
  never affects ``contentHash`` either way). Identical pins therefore serialise
  to byte-identical files. Opt into a human-readable stamp with
  ``NOVIUM_LOCK_TIMESTAMP=1`` or ``save(..., reproducible=False)``.
* ``platform`` / ``arch`` / ``python`` — the host the lock was resolved on, so a
  consumer knows which bytes the pins describe.
* ``verify_content_hash()`` — recompute and compare, giving ``nupm lock verify``
  a real integrity check rather than only "checksum is non-empty".
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .manifest import SemVer
from .platform_tag import host_arch, host_platform, python_tag

LOCKFILE_NAMES = ["novium.lock.json", "novium.lock", "nupm.lock.json"]

#: Current lockfile schema version. v2 = deterministic-by-default (no
#: wall-clock stamp unless requested). Older versions still load.
LOCKFILE_VERSION = 2


@dataclass
class LockEntry:
    name: str
    version: SemVer
    kind: str
    source: str
    checksum: str
    dependencies: dict[str, str] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "version": str(self.version),
            "kind": self.kind,
            "source": self.source,
            "checksum": self.checksum,
        }
        if self.dependencies:
            d["dependencies"] = self.dependencies
        if self.options:
            d["options"] = self.options
        return d


@dataclass
class Lockfile:
    """Deterministic, reproducible lockfile structure."""
    version: int = LOCKFILE_VERSION
    generated_at: str = field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat())
    packages: dict[str, LockEntry] = field(default_factory=dict)
    #: Host the pins were resolved for (informational; excluded from contentHash).
    platform: str = field(default_factory=host_platform)
    arch: str = field(default_factory=host_arch)
    python: str = field(default_factory=python_tag)
    #: Build/run target (e.g. ``novium_n1``); informational, excluded from contentHash.
    target: str = ""
    #: sha256 of the pins as read from disk (empty for in-memory locks).
    content_hash: str = ""

    # --- determinism -------------------------------------------------------
    def _pins_payload(self) -> dict[str, Any]:
        """The reproducibility-critical subset: version + sorted packages."""
        return {
            "lockfileVersion": self.version,
            "packages": {
                name: entry.to_dict()
                for name, entry in sorted(self.packages.items())
            },
        }

    def compute_content_hash(self) -> str:
        """sha256 over the resolved pins (timestamp/host excluded)."""
        payload = json.dumps(self._pins_payload(), sort_keys=True,
                             separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def to_dict(self, reproducible: bool | None = None) -> dict[str, Any]:
        d = self._pins_payload()
        d["contentHash"] = self.compute_content_hash()
        d["platform"] = self.platform
        d["arch"] = self.arch
        d["python"] = self.python
        if self.target:
            d["target"] = self.target
        if not self._reproducible(reproducible):
            d["generatedAt"] = self.generated_at
        return d

    @staticmethod
    def _reproducible(flag: bool | None) -> bool:
        """Resolve the reproducibility mode.

        Deterministic output is the **default** (no wall-clock stamp), so
        unchanged pins serialise byte-identically. A stamp can be opted into
        with ``reproducible=False``, ``NOVIUM_LOCK_TIMESTAMP=1``; the legacy
        ``NOVIUM_LOCK_DETERMINISTIC=1`` still forces determinism.
        """
        if flag is not None:
            return flag
        if os.environ.get("NOVIUM_LOCK_DETERMINISTIC", "") == "1":
            return True
        return os.environ.get("NOVIUM_LOCK_TIMESTAMP", "") != "1"

    def to_json(self, indent: int = 2, reproducible: bool | None = None) -> str:
        return json.dumps(self.to_dict(reproducible), indent=indent, sort_keys=True) + "\n"

    def save(self, directory: Path | None = None, reproducible: bool | None = None) -> Path:
        """Atomically write novium.lock.json in directory.

        Output is deterministic by default (no ``generatedAt``), so identical
        pins produce byte-identical files. Pass ``reproducible=False`` (or set
        ``NOVIUM_LOCK_TIMESTAMP=1``) to include a wall-clock timestamp.
        """
        target_dir = directory or Path.cwd()
        target_file = target_dir / "novium.lock.json"
        target_file.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target_file.parent, delete=False) as tf:
            tf.write(self.to_json(reproducible=reproducible))
            temp_path = Path(tf.name)
        temp_path.replace(target_file)
        self.content_hash = self.compute_content_hash()
        return target_file

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Lockfile:
        version = int(data.get("lockfileVersion", 1))
        gen_at = str(data.get("generatedAt", ""))
        packages: dict[str, LockEntry] = {}

        raw_pkgs = data.get("packages", {})
        if isinstance(raw_pkgs, dict):
            for name, p_data in raw_pkgs.items():
                if isinstance(p_data, dict):
                    packages[name] = LockEntry(
                        name=str(p_data.get("name", name)),
                        version=SemVer.parse(str(p_data.get("version", "0.0.0"))),
                        kind=str(p_data.get("kind", "lang")),
                        source=str(p_data.get("source", "")),
                        checksum=str(p_data.get("checksum", "")),
                        dependencies=dict(p_data.get("dependencies", {})),
                        options=dict(p_data.get("options", {})),
                    )

        return cls(
            version=version,
            generated_at=gen_at,
            packages=packages,
            platform=str(data.get("platform", "") or host_platform()),
            arch=str(data.get("arch", "") or host_arch()),
            python=str(data.get("python", "") or python_tag()),
            target=str(data.get("target", "") or ""),
            content_hash=str(data.get("contentHash", "")),
        )

    @classmethod
    def load(cls, file_or_dir: Path | str) -> Lockfile | None:
        p = Path(file_or_dir).resolve()
        if p.is_dir():
            for name in LOCKFILE_NAMES:
                candidate = p / name
                if candidate.is_file():
                    p = candidate
                    break
            else:
                return None

        if not p.is_file():
            return None

        try:
            content = p.read_text(encoding="utf-8")
            data = json.loads(content)
            return cls.from_dict(data)
        except Exception:
            return None

    def verify_checksums(self) -> list[str]:
        """Return human-readable problems; empty means the lockfile is coherent.

        Checks: every entry has a non-empty checksum, no duplicate plain names
        across different kinds (which would confuse kind-unaware consumers),
        and all versions parse.
        """
        problems: list[str] = []
        seen: dict[str, str] = {}
        for name, entry in self.packages.items():
            if not entry.checksum:
                problems.append(f"{name}: missing checksum (lockfile not trustworthy)")
            base = name.split(":", 1)[-1]
            kind = entry.kind or (name.split(":", 1)[0] if ":" in name else "?")
            # Kind-qualified keys (lang:foo, cabi:foo) are already disambiguated;
            # only flag conflation for v1 plain-name keys.
            if ":" not in name and base in seen and seen[base] != kind:
                problems.append(
                    f"{base}: present as both '{seen[base]}' and '{kind}' "
                    f"- kind-unaware tools will conflate them")
            elif ":" not in name:
                seen.setdefault(base, kind)
            try:
                str(entry.version)
            except Exception as exc:
                problems.append(f"{name}: bad version: {exc}")
        return problems

    def verify_content_hash(self) -> list[str]:
        """Recompute the content hash and compare against the stored one.

        An empty stored hash (legacy v1.0 lockfile) is reported as
        unverifiable rather than corrupt, so the gate stays honest.
        """
        problems: list[str] = []
        actual = self.compute_content_hash()
        if not self.content_hash:
            problems.append("contentHash: absent (legacy lockfile — run `nupm i` to stamp)")
        elif actual != self.content_hash:
            problems.append(
                f"contentHash: mismatch (stored {self.content_hash[:16]}..., "
                f"recomputed {actual[:16]}...) - lockfile was edited or corrupted")
        return problems
