"""Native and multi-ecosystem builder integration for the Novium stack (CMake, Ninja, Cargo, Python, Go)."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


class BuildError(RuntimeError):
    pass


@dataclass
class BuildResult:
    success: bool
    returncode: int
    system: str
    output: str
    artifacts: list[Path]


class ProjectBuilder:
    """Invokes the appropriate build tool for any component in the Novium stack."""

    @staticmethod
    def detect_build_system(project_dir: Path) -> str:
        """Detect primary build system from files present."""
        if (project_dir / "CMakeLists.txt").is_file():
            return "cmake"
        if (project_dir / "Cargo.toml").is_file():
            return "cargo"
        if (project_dir / "go.mod").is_file():
            return "go"
        if (project_dir / "pyproject.toml").is_file() or (project_dir / "setup.py").is_file():
            return "python"
        return "generic"

    @classmethod
    def build(
        cls,
        project_dir: Path,
        system: str | None = None,
        profile: str = "release",
        generator: str = "Ninja",
    ) -> BuildResult:
        p_dir = Path(project_dir).resolve()
        sys_type = system or cls.detect_build_system(p_dir)

        if sys_type == "cmake":
            return cls._build_cmake(p_dir, profile, generator)
        elif sys_type == "cargo":
            return cls._build_cargo(p_dir, profile)
        elif sys_type == "go":
            return cls._build_go(p_dir)
        elif sys_type == "python":
            return cls._build_python(p_dir)
        else:
            return BuildResult(True, 0, "none", "No specific build system needed.", [])

    @staticmethod
    def _run_cmd(args: list[str], cwd: Path) -> tuple[int, str]:
        try:
            res = subprocess.run(
                args,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=300,
                errors="replace",
            )
            out = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
            return res.returncode, out
        except Exception as e:
            return -1, str(e)

    @classmethod
    def _build_cmake(cls, cwd: Path, profile: str, generator: str) -> BuildResult:
        build_dir = cwd / "build"
        build_dir.mkdir(parents=True, exist_ok=True)

        # Configure
        cfg_args = [
            "cmake",
            "-S", str(cwd),
            "-B", str(build_dir),
            "-G", generator,
            f"-DCMAKE_BUILD_TYPE={profile.capitalize()}",
        ]
        rc, out = cls._run_cmd(cfg_args, cwd)
        if rc != 0:
            return BuildResult(False, rc, "cmake", f"CMake configure failed:\n{out}", [])

        # Build
        bld_args = ["cmake", "--build", str(build_dir), "--config", profile.capitalize()]
        rc, out_build = cls._run_cmd(bld_args, cwd)
        combined_out = out + "\n" + out_build

        artifacts: list[Path] = []
        if rc == 0:
            for ext in [".exe", ".dll", ".so", ".a", ".lib"]:
                # Recursive: multi-config generators emit into build/<Config>/.
                artifacts.extend(p for p in build_dir.rglob(f"*{ext}") if p.is_file())

        return BuildResult(rc == 0, rc, "cmake", combined_out, artifacts)

    @classmethod
    def _build_cargo(cls, cwd: Path, profile: str) -> BuildResult:
        args = ["cargo", "build"]
        if profile.lower() == "release":
            args.append("--release")

        rc, out = cls._run_cmd(args, cwd)
        artifacts: list[Path] = []
        if rc == 0:
            target_sub = "release" if profile.lower() == "release" else "debug"
            custom = os.environ.get("CARGO_TARGET_DIR", "").strip()
            target_dir = (Path(custom) if custom else cwd / "target") / target_sub
            if target_dir.is_dir():
                for ext in [".exe", ".dll", ".so", ".rlib"]:
                    artifacts.extend(list(target_dir.glob(f"*{ext}")))

        return BuildResult(rc == 0, rc, "cargo", out, artifacts)

    @classmethod
    def _build_go(cls, cwd: Path) -> BuildResult:
        rc, out = cls._run_cmd(["go", "build", "./..."], cwd)
        return BuildResult(rc == 0, rc, "go", out, [])

    @classmethod
    def _build_python(cls, cwd: Path) -> BuildResult:
        rc, out = cls._run_cmd([sys.executable, "-m", "pip", "install", "-e", "."], cwd)
        return BuildResult(rc == 0, rc, "python", out, [])
