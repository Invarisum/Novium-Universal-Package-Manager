#!/usr/bin/env python3
"""Build the optional native fast-path helper (`nupm-fast`).

Handles `--version` and mistyped commands before Python starts. If no C++
compiler is available, the build is skipped and NUPM works exactly as before.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "cpp" / "fastcli.cpp"
_VC_ROOT: Path | None = None


def project_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    body = text.split("[project]", 1)[-1].split("\n[", 1)[0]
    for line in body.splitlines():
        if line.strip().startswith("version"):
            value = line.split("=", 1)[1].strip().strip('"\'')
            return re.sub(r"\+l(\d+)$", r"-l\1", value)
    return "1.4-l2"


def _msvc_cl() -> str | None:
    """Find cl.exe via vswhere even when msvc-dev-cmd did not set PATH."""
    program_files = (os.environ.get("PROGRAMFILES(X86)")
                     or os.environ.get("PROGRAMFILES") or r"C:\Program Files (x86)")
    vswhere = Path(program_files) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        return None
    try:
        result = subprocess.run(
            [str(vswhere), "-latest", "-products", "*",
             "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
             "-property", "installationPath"],
            capture_output=True, text=True, timeout=20, check=False)
        root = Path(result.stdout.strip().splitlines()[0])
        candidates = sorted((root / "VC" / "Tools" / "MSVC").glob(
            "*/bin/Hostx64/x64/cl.exe"))
        if candidates:
            global _VC_ROOT
            _VC_ROOT = root
            return str(candidates[-1])
    except (OSError, IndexError, subprocess.SubprocessError):
        pass
    return None


def compiler() -> list[str] | None:
    override = os.environ.get("NOVIUM_CXX", "").strip()
    if override:
        return [override]
    if sys.platform == "win32":
        # Prefer MSVC over MinGW g++: GitHub-hosted images ship MinGW, whose
        # dynamically linked libstdc++/libgcc crash with
        # STATUS_DLL_NOT_FOUND on clean machines (the fast client is the
        # first thing every shim runs).
        found = shutil.which("cl")
        if found:
            return [found]
        cl = _msvc_cl()
        if cl:
            return [cl]
    for name in ("g++", "clang++", "clang-cl", "cl"):
        found = shutil.which(name)
        if found:
            return [found]
    return None


def _vc_env() -> dict[str, str] | None:
    """Supply INCLUDE/LIB when cl.exe was found without msvc-dev-cmd."""
    if _VC_ROOT is None:
        return None
    env = os.environ.copy()
    msvc_dirs = sorted((_VC_ROOT / "VC" / "Tools" / "MSVC").iterdir())
    if not msvc_dirs:
        return None
    msvc = msvc_dirs[-1]
    includes = [str(msvc / "include")]
    libs = [str(msvc / "lib" / "x64")]
    kits = Path(os.environ.get("WINDOWSSDKDIR")
                or r"C:\Program Files (x86)\Windows Kits\10")
    include_root, lib_root = kits / "Include", kits / "Lib"
    if include_root.is_dir():
        version_dirs = sorted(d for d in include_root.iterdir() if d.is_dir())
        if version_dirs:
            for part in ("um", "shared", "ucrt", "winrt"):
                includes.append(str(version_dirs[-1] / part))
    if lib_root.is_dir():
        version_dirs = sorted(d for d in lib_root.iterdir() if d.is_dir())
        if version_dirs:
            for part in ("um", "ucrt"):
                libs.append(str(version_dirs[-1] / part / "x64"))
    env["INCLUDE"] = ";".join(includes)
    env["LIB"] = ";".join(libs)
    env["LIBPATH"] = ";".join(libs)
    return env


def _dynamic_runtime_imports(path: Path) -> list[str]:
    """Imported DLLs beyond the Windows OS baseline (libstdc++/libgcc/MSVC
    redistributables). The fast client runs first on every machine,
    including bare ones, so it must never depend on them."""
    import struct

    prefixes = ("libgcc", "libstdc++", "msvcp", "vcruntime")
    try:
        data = path.read_bytes()
        pe_off = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe_off:pe_off + 4] != b"PE\0\0":
            return []
        coff = pe_off + 4
        num_sections = struct.unpack_from("<H", data, coff + 2)[0]
        opt_size = struct.unpack_from("<H", data, coff + 16)[0]
        opt = coff + 20
        magic = struct.unpack_from("<H", data, opt)[0]
        imp_rva, _ = struct.unpack_from("<II", data, opt + (96 if magic == 0x10B else 112) + 8)
        sections = []
        sec_off = opt + opt_size
        for i in range(num_sections):
            base = sec_off + i * 40
            vsize, vaddr, rawsize, rawoff = struct.unpack_from(
                "<IIII", data, base + 8)
            sections.append((vaddr, max(vsize, rawsize), rawoff))

        def rva2off(rva: int) -> int:
            for vaddr, span, rawoff in sections:
                if vaddr <= rva < vaddr + span:
                    return rawoff + (rva - vaddr)
            return rva

        bad = []
        off = rva2off(imp_rva)
        while True:
            _, _, _, name_rva, _ = struct.unpack_from("<IIIII", data, off)
            if name_rva == 0:
                break
            noff = rva2off(name_rva)
            name = data[noff:data.index(b"\0", noff)].decode("ascii", "replace")
            if name.lower().startswith(prefixes):
                bad.append(name)
            off += 20
        return bad
    except Exception:
        return []


def main(argv: list[str] | None = None) -> int:
    command = compiler()
    if not SOURCE.is_file():
        print("accelerator: source missing; skipping", file=sys.stderr)
        return 0
    if command is None:
        print("accelerator: no C++ compiler found; skipping (optional)")
        return 0
    output = ROOT / "dist" / "windows" / ("nupm-fast.exe" if sys.platform == "win32"
                                          else "nupm-fast")
    output.parent.mkdir(parents=True, exist_ok=True)
    define = f"NUPM_VERSION=\"{project_version()}\""
    if command[0].endswith("cl") or command[0].lower().endswith("cl.exe"):
        obj = output.parent / "nupm-fast.obj"
        # /MT: statically link the CRT so clean machines need no VC++ redist.
        args = [*command, "/EHsc", "/O2", "/MT", f"/D{define}", f"/Fo:{obj}",
                f"/Fe:{output}", str(SOURCE)]
    else:
        # Modern MSVC STL headers require C++14+; C++17 also lets the helper
        # build with clang-cl-style toolchains on the release runners.
        args = [*command, "-O2", "-std=c++17", f"-D{define}", "-o", str(output),
                str(SOURCE)]
        if sys.platform == "win32":
            # Static libgcc/libstdc++: no MinGW runtime DLLs on clean PCs.
            args += ["-static-libgcc", "-static-libstdc++", "-lws2_32"]
    print("+", " ".join(args), flush=True)
    subprocess.run(args, cwd=ROOT, check=True, env=_vc_env())
    if sys.platform == "win32" and output.is_file():
        bad = _dynamic_runtime_imports(output)
        if bad:
            print(f"accelerator: {output.name} dynamically links {bad}; "
                  "refusing to ship (clean machines lack these DLLs)",
                  file=sys.stderr)
            return 1
    print(f"accelerator: built {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
