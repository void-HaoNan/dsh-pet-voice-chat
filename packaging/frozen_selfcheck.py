# -*- coding: utf-8 -*-
"""冻结包自检（``<exe> --self-check --self-check-out report.json``）。

用途：在**冻结进程内**真实验证运行期能力，而不是从外部读文件猜——外部文件
都在但 import 链断掉（DLL 缺失、hook 漏收、资源路径错）只有进程内才能发现。
CI 的 ``scripts/build_release.ps1`` / ``scripts/verify_installer.ps1`` 会调用它。

检查项（只读本地文件，不联网、不写用户数据目录）：
1. 关键运行时模块可 import（keyring / aiohttp / Qt / OCR / 记忆编码器 / Windows 凭据后端）；
2. 随包资源存在且非空（记忆模型、OCR 模型、角色素材、图标、合规文档、桥接插件清单）；
3. 随包 ffmpeg 可定位（imageio_ffmpeg.get_ffmpeg_exe() 指向真实文件）。

输出 JSON：``{"ok": bool, "frozen": bool, "version": "...", "imports": {...},
"resources": {...}, "tools": {...}}``；退出码 0 通过 / 1 失败。
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

#: 关键运行时模块：缺失即冻结包不可用（或核心功能不可用）。
SELF_CHECK_MODULES = (
    "keyring",
    "aiohttp",
    "certifi",
    "psutil",
    "PIL",
    "imageio_ffmpeg",
    "numpy",
    "cv2",
    "onnxruntime",
    "rapidocr",
    "tokenizers",
    "shiboken6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtMultimedia",
)
#: 仅 Windows 需要的模块（keyring 的 Windows 后端实现）。
WINDOWS_ONLY_MODULES = ("win32ctypes.pywin32.win32cred",)

#: 必须存在且非空的随包资源（相对 _MEIPASS / 仓库根）。
REQUIRED_RESOURCE_FILES = (
    "resources/memory_models/bge-small-zh-v1.5-int8.onnx",
    "resources/memory_models/tokenizer.json",
    "resources/memory_models/manifest.json",
    "assets/icon.ico",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "PRIVACY.md",
    "THIRD_PARTY_BUNDLE.md",
    "integrations/dsh-pet-bridge/package.json",
)
#: 必须包含至少一个文件的资源目录。
REQUIRED_RESOURCE_DIRS = (
    "resources/rapidocr_models",
    "assets/characters",
)
#: 目录里必须存在的文件后缀（每个目录要求至少一个匹配文件）。
DIR_REQUIRED_SUFFIXES = {
    "resources/rapidocr_models": (".onnx",),
    "assets/characters": (".webm", ".gif", ".png", ".json"),
}


def _module_version(module) -> str:
    value = getattr(module, "__version__", "")
    if value:
        return str(value)
    name = getattr(module, "__name__", "")
    try:
        from importlib import metadata

        return str(metadata.version(name) or "")
    except Exception:  # noqa: BLE001
        return ""


def _default_root() -> Path:
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root)
    return Path(__file__).resolve().parents[1]


def _imported_modules() -> tuple[str, ...]:
    modules = list(SELF_CHECK_MODULES)
    if sys.platform == "win32":
        modules.extend(WINDOWS_ONLY_MODULES)
    return tuple(modules)


def _check_imports(importer) -> dict:
    result: dict[str, dict] = {}
    for name in _imported_modules():
        try:
            module = importer(name)
        except Exception as exc:  # noqa: BLE001
            result[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        else:
            result[name] = {"ok": True, "version": _module_version(module)}
    return result


def _check_resources(root: Path) -> dict:
    result: dict[str, dict] = {}
    for relative in REQUIRED_RESOURCE_FILES:
        path = root / relative
        try:
            size = path.stat().st_size if path.is_file() else 0
        except OSError:
            size = 0
        result[relative] = {
            "ok": size > 0,
            "size": size,
            "detail": "ok" if size > 0 else "missing-or-empty",
        }
    for relative in REQUIRED_RESOURCE_DIRS:
        directory = root / relative
        suffixes = DIR_REQUIRED_SUFFIXES.get(relative)
        count = 0
        try:
            for _dirpath, _dirnames, filenames in os.walk(directory):
                for filename in filenames:
                    if suffixes and not filename.lower().endswith(suffixes):
                        continue
                    count += 1
        except OSError:
            count = 0
        result[relative] = {
            "ok": count > 0,
            "files": count,
            "detail": "ok" if count > 0 else "missing-or-empty",
        }
    return result


def _check_tools(imports: dict) -> dict:
    result: dict[str, dict] = {}
    if not imports.get("imageio_ffmpeg", {}).get("ok"):
        result["ffmpeg"] = {"ok": False, "detail": "imageio_ffmpeg not importable"}
        return result
    try:
        import imageio_ffmpeg

        path = imageio_ffmpeg.get_ffmpeg_exe()
        ok = bool(path) and os.path.isfile(path)
        result["ffmpeg"] = {"ok": ok, "path": str(path or "")}
    except Exception as exc:  # noqa: BLE001
        result["ffmpeg"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return result


def _app_version() -> str:
    try:
        from pet import __version__

        return str(__version__)
    except Exception:  # noqa: BLE001
        return ""


def build_report(*, root=None, importer=None) -> dict:
    """构建自检报告（不抛异常；所有失败都记在报告里）。"""
    importer = importer or importlib.import_module
    base = Path(root) if root is not None else _default_root()
    imports = _check_imports(importer)
    resources = _check_resources(base)
    tools = _check_tools(imports)
    ok = (
        all(item.get("ok") for item in imports.values())
        and all(item.get("ok") for item in resources.values())
        and all(item.get("ok") for item in tools.values())
    )
    return {
        "ok": bool(ok),
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": os.path.abspath(sys.executable),
        "version": _app_version(),
        "root": str(base),
        "imports": imports,
        "resources": resources,
        "tools": tools,
    }


def run_self_check(argv=None, *, root=None, importer=None, emit=None) -> int:
    # allow_abbrev=False：否则 `--self-check` 会被当成 `--self-check-out` 的前缀缩写，
    # argparse 把紧随其后的 `--self-check-out` 当成它的值而报 "expected one argument"。
    parser = argparse.ArgumentParser(
        prog="dsh-pet-voice-chat --self-check", allow_abbrev=False)
    parser.add_argument("--self-check-out", default="", help="报告输出路径")
    args, _unknown = parser.parse_known_args(list(sys.argv[1:] if argv is None else argv))
    report = build_report(root=root, importer=importer)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.self_check_out:
        out = Path(args.self_check_out)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
        except OSError:
            pass
    if emit is not None:
        emit(text)
    else:
        try:
            print(text)
        except (OSError, AttributeError, ValueError):
            pass
    return 0 if report["ok"] else 1
