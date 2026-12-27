# -*- coding: utf-8 -*-
"""生成 PyInstaller Windows 版本资源（VSVersionInfo），版本唯一来源 pet/__init__.py。

用法（仓库根目录）::

    python scripts/gen_version_info.py --output build-onedir/version_info.txt
    python scripts/gen_version_info.py --print-version

设计口径：
- 版本号只从 ``pet/__init__.py`` 读取（正则读取源码文本，不 import pet，避免把
  Qt/运行时依赖拖进构建辅助脚本）；
- 输出为 PyInstaller ``--version-file`` 接受的 ``VSVersionInfo(...)`` 文本，UTF-8；
- 文件描述/产品名与安装器一致（中文显示名「实时语音桌宠」），内部名/原始文件名
  固定为正式名 ``dsh-pet-voice-chat``。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "dsh-pet-voice-chat"
APP_DISPLAY_NAME = "实时语音桌宠"
COMPANY_NAME = "dsh-pet-voice-chat contributors"
LEGAL_COPYRIGHT = "Copyright (C) 2026 dsh-pet-voice-chat contributors; MIT License"
_VERSION_RE = re.compile(r"""^__version__\s*=\s*['"]([^'"]+)['"]""", re.M)


def read_version(root: Path | None = None) -> str:
    """从 ``pet/__init__.py`` 读取版本号；读不到时抛 ValueError。"""
    base = Path(root) if root is not None else ROOT
    init = base / "pet" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    match = _VERSION_RE.search(text)
    if not match:
        raise ValueError(f"读不到版本号（pet/__init__.py 缺少 __version__）：{init}")
    return match.group(1).strip()


def version_tuple(version: str) -> tuple[int, int, int, int]:
    """把 ``X.Y.Z`` 解析为 Windows 版本四元组；非数字段按 0 处理。"""
    parts: list[int] = []
    for segment in str(version).lstrip("vV").split(".")[:4]:
        digits = ""
        for char in segment:
            if char.isdigit():
                digits += char
            else:
                break
        parts.append(int(digits) if digits else 0)
    while len(parts) < 4:
        parts.append(0)
    return parts[0], parts[1], parts[2], parts[3]


def render_version_info(version: str, *, exe_name: str = f"{APP_NAME}.exe") -> str:
    """渲染 PyInstaller VSVersionInfo 文本（UTF-8，首行声明编码）。"""
    nums = version_tuple(version)
    tuple_text = ", ".join(str(n) for n in nums)
    return f"""# UTF-8
# 由 scripts/gen_version_info.py 生成，版本来源 pet/__init__.py；不要手工修改。
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({tuple_text}),
    prodvers=({tuple_text}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('080404B0', [
        StringStruct('CompanyName', '{COMPANY_NAME}'),
        StringStruct('FileDescription', '{APP_DISPLAY_NAME}'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', '{APP_NAME}'),
        StringStruct('LegalCopyright', '{LEGAL_COPYRIGHT}'),
        StringStruct('OriginalFilename', '{exe_name}'),
        StringStruct('ProductName', '{APP_DISPLAY_NAME}'),
        StringStruct('ProductVersion', '{version}')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def write_version_info(output: Path | str, version: str, *, exe_name: str = f"{APP_NAME}.exe") -> Path:
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_version_info(version, exe_name=exe_name), encoding="utf-8")
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成 PyInstaller Windows 版本资源")
    parser.add_argument("--root", default=str(ROOT), help="仓库根目录")
    parser.add_argument("--output", default="", help="输出文件（默认打印到 stdout）")
    parser.add_argument("--exe-name", default=f"{APP_NAME}.exe", help="OriginalFilename")
    parser.add_argument("--print-version", action="store_true", help="只打印版本号")
    args = parser.parse_args(argv)
    version = read_version(Path(args.root))
    if args.print_version:
        print(version)
        return 0
    text = render_version_info(version, exe_name=args.exe_name)
    if args.output:
        out = write_version_info(args.output, version, exe_name=args.exe_name)
        print(f"[version_info] {out} (version {version})")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
