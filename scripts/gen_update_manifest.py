# -*- coding: utf-8 -*-
"""生成 / 校验应用更新清单 ``update.json``（发布流水线单一出口）。

用法（仓库根目录）::

    python scripts/gen_update_manifest.py --write --dist dist-onedir --tag v0.1.0 \
        --notes-file docs/releases/0.1.0.md
    python scripts/gen_update_manifest.py --check --dist dist-onedir
    python scripts/gen_update_manifest.py --check-tag "${{ github.ref_name }}"

口径：
- 版本唯一来源 ``pet/__init__.py``（不读第二处）；发布 tag 必须等于 ``v<version>``；
- 只登记发布物：``dsh-pet-voice-chat-setup.exe``（安装器）与
  ``dsh-pet-voice-chat-portable.zip``（便携包），每个资产写
  ``url / urls / size / sha256 / platform / kind``；
- ``urls`` 第一条是 GitHub Release 正式地址，其后是 gh-proxy 镜像（内容身份由
  sha256 兜底，镜像只改路由，与 ``pet/updater.py`` 的可信主机白名单一致）；
- ``--write`` 同时写 ``<dist>/SHA256SUMS.txt``（``<sha256>  <name>``，``sha256sum -c`` 兼容）；
- ``--check`` 校验现有清单与当前版本/产物一致（版本、sha256、size、SHA256SUMS.txt），不一致退出 1。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO = "void-HaoNan/dsh-pet-voice-chat"
DEFAULT_QUARK_PAN_URL = "https://pan.quark.cn/s/4a7147c3e6e6?pwd=Y9mg"
DEFAULT_DEEPSEEK_WEB_URL = "https://chat.deepseek.com/"
DEFAULT_OUTPUT = "update.json"
INSTALLER_NAME = "dsh-pet-voice-chat-setup.exe"
PORTABLE_NAME = "dsh-pet-voice-chat-portable.zip"
SUMS_NAME = "SHA256SUMS.txt"
#: 资产名 -> (kind, variant)；顺序即写入清单的顺序。
RELEASE_ASSETS = (
    (INSTALLER_NAME, "installer", "release"),
    (PORTABLE_NAME, "portable", "release"),
)
#: GitHub 加速镜像（与 pet/updater.py::_TRUSTED_ASSET_HOSTS 对齐）。
MIRROR_PREFIXES = (
    "https://gh-proxy.com/",
    "https://mirror.ghproxy.com/",
)
_VERSION_RE = re.compile(r"""^__version__\s*=\s*['"]([^'"]+)['"]""", re.M)
_TAG_RE = re.compile(r"^v(\d+(?:\.\d+){0,3})$")


def read_version(root: Path | None = None) -> str:
    base = Path(root) if root is not None else ROOT
    init = base / "pet" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    match = _VERSION_RE.search(text)
    if not match:
        raise ValueError(f"读不到版本号（pet/__init__.py 缺少 __version__）：{init}")
    return match.group(1).strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_url(repo: str, tag: str, name: str) -> str:
    return f"https://github.com/{repo}/releases/download/{tag}/{name}"


def asset_urls(repo: str, tag: str, name: str) -> list[str]:
    primary = release_url(repo, tag, name)
    urls = [primary]
    for prefix in MIRROR_PREFIXES:
        urls.append(prefix + primary)
    return urls


def _find_artifact(dist_dir: Path, name: str) -> Path | None:
    candidates = [dist_dir / name, dist_dir / "installer" / name]
    for path in candidates:
        if path.is_file():
            return path
    return None


def build_manifest(
    *,
    dist_dir: Path,
    version: str,
    tag: str,
    notes: str = "",
    repo: str = DEFAULT_REPO,
    root: Path | None = None,
) -> dict:
    """由构建产物生成清单；缺安装器时抛 FileNotFoundError。"""
    dist = Path(dist_dir)
    assets: dict[str, dict] = {}
    missing: list[str] = []
    for name, kind, variant in RELEASE_ASSETS:
        path = _find_artifact(dist, name)
        if path is None:
            if name == INSTALLER_NAME:
                missing.append(name)
            continue
        assets[name] = {
            "fileName": name,
            "urls": asset_urls(repo, tag, name),
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
            "platform": "windows",
            "kind": kind,
            "variant": variant,
        }
    if missing:
        raise FileNotFoundError(
            "缺少发布资产：" + ", ".join(missing) + f"（在 {dist} 下未找到）")
    return {
        "version": version,
        "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
        "notes": notes,
        "links": {
            "github_url": f"https://github.com/{repo}",
            "quark_pan_url": DEFAULT_QUARK_PAN_URL,
            "deepseek_web_url": DEFAULT_DEEPSEEK_WEB_URL,
        },
        "assets": assets,
    }


def check_manifest(
    manifest: dict,
    *,
    version: str,
    dist_dir: Path | None = None,
) -> list[str]:
    """校验清单与当前版本/产物一致性；返回问题列表（空 = 通过）。"""
    problems: list[str] = []
    if not isinstance(manifest, dict):
        return ["update.json 不是 JSON 对象"]
    got_version = str(manifest.get("version") or "").lstrip("vV")
    if got_version != version:
        problems.append(f"版本不一致：update.json={got_version!r}，pet/__init__.py={version!r}")
    assets = manifest.get("assets")
    if not isinstance(assets, dict) or not assets:
        problems.append("update.json 缺少 assets")
        return problems
    if INSTALLER_NAME not in assets:
        problems.append(f"update.json 缺少安装器资产 {INSTALLER_NAME}")
    for name, item in assets.items():
        if not isinstance(item, dict):
            problems.append(f"资产 {name} 不是结构化对象")
            continue
        digest = str(item.get("sha256") or "")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            problems.append(f"资产 {name} 的 sha256 非法：{digest!r}")
        size = item.get("size")
        if not isinstance(size, int) or size <= 0:
            problems.append(f"资产 {name} 的 size 非法：{size!r}")
        urls = item.get("urls") or item.get("url")
        if not urls:
            problems.append(f"资产 {name} 缺少下载地址")
        if dist_dir is not None:
            path = _find_artifact(Path(dist_dir), name)
            if path is None:
                problems.append(f"dist 中找不到资产 {name}")
                continue
            if isinstance(size, int) and path.stat().st_size != size:
                problems.append(f"资产 {name} 大小不符：清单 {size}，产物 {path.stat().st_size}")
            if re.fullmatch(r"[0-9a-f]{64}", digest) and sha256_file(path) != digest:
                problems.append(f"资产 {name} 的 sha256 与产物不符")
    return problems


def render_sha256sums(manifest: dict) -> str:
    """把清单里的资产渲染成 ``sha256sum -c`` 兼容的 SHA256SUMS 文本。"""
    lines = []
    for name, item in (manifest.get("assets") or {}).items():
        digest = str(item.get("sha256") or "")
        lines.append(f"{digest}  {name}")
    return "\n".join(lines) + "\n"


def write_sha256sums(manifest: dict, dist_dir: Path) -> Path:
    path = Path(dist_dir) / SUMS_NAME
    path.write_text(render_sha256sums(manifest), encoding="utf-8")
    return path


def check_sha256sums(manifest: dict, dist_dir: Path) -> list[str]:
    """校验 dist 下的 SHA256SUMS.txt 与清单一致（发布附件包含它，缺了也要报）。"""
    path = Path(dist_dir) / SUMS_NAME
    if not path.is_file():
        return [f"缺少校验和文件 {path}"]
    recorded: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            recorded[parts[1].lstrip("*")] = parts[0]
    problems: list[str] = []
    for name, item in (manifest.get("assets") or {}).items():
        if recorded.get(name) != str(item.get("sha256") or ""):
            problems.append(f"{SUMS_NAME} 与清单的 {name} sha256 不一致")
    return problems


def check_tag(tag: str, version: str) -> list[str]:
    """tag 形如 vX.Y.Z 时必须等于 v<version>；分支名等非 tag 引用忽略。"""
    raw = str(tag or "").strip()
    if not raw:
        return []
    if raw.startswith("refs/tags/"):
        raw = raw[len("refs/tags/"):]
    if not _TAG_RE.match(raw):
        return []
    expected = f"v{version}"
    if raw != expected:
        return [f"发布 tag 与版本不一致：tag={raw!r}，期望 {expected!r}（pet/__init__.py）"]
    return []


def _read_notes(args) -> str:
    if args.notes_file:
        return Path(args.notes_file).read_text(encoding="utf-8").strip()
    return str(args.notes or "")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="生成/校验 update.json 发布清单")
    parser.add_argument("--root", default=str(ROOT), help="仓库根目录")
    parser.add_argument("--dist", default="dist-onedir", help="构建产物目录")
    parser.add_argument("--tag", default="", help="发布 tag（缺省为 v<version>）")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="GitHub 仓库 slug")
    parser.add_argument("--notes", default="", help="更新说明文本")
    parser.add_argument("--notes-file", default="", help="从文件读取更新说明")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="清单输出/校验路径")
    parser.add_argument("--write", action="store_true", help="由产物生成并写入清单")
    parser.add_argument("--check", action="store_true", help="校验现有清单与版本/产物一致")
    parser.add_argument("--check-tag", default="", help="校验发布 tag 与版本一致（分支名忽略）")
    parser.add_argument("--print-version", action="store_true", help="打印版本号")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root)
    version = read_version(root)
    if args.print_version:
        print(version)
        return 0
    exit_code = 0
    if args.check_tag:
        problems = check_tag(args.check_tag, version)
        for item in problems:
            print(f"[tag] {item}", file=sys.stderr)
        if problems:
            exit_code = 1
        else:
            print(f"[tag] ok ({args.check_tag})")
    if args.write:
        tag = args.tag.strip() or f"v{version}"
        problems = check_tag(tag, version)
        if problems:
            for item in problems:
                print(f"[manifest] {item}", file=sys.stderr)
            return 1
        manifest = build_manifest(
            dist_dir=Path(args.dist),
            version=version,
            tag=tag,
            notes=_read_notes(args),
            repo=args.repo,
            root=root,
        )
        output = Path(args.output)
        if not output.is_absolute():
            output = root / output
        output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        sums_path = write_sha256sums(manifest, Path(args.dist))
        print(f"[manifest] wrote {output} (version {version}, assets {list(manifest['assets'])})")
        print(f"[manifest] wrote {sums_path}")
    if args.check:
        path = Path(args.output)
        if not path.is_absolute():
            path = root / path
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"[manifest] 读取失败：{path}（{exc}）", file=sys.stderr)
            return 1
        dist_dir = Path(args.dist) if args.dist else None
        problems = check_manifest(manifest, version=version, dist_dir=dist_dir)
        if dist_dir is not None:
            problems += check_sha256sums(manifest, dist_dir)
        for item in problems:
            print(f"[manifest] {item}", file=sys.stderr)
        if problems:
            return 1
        print(f"[manifest] ok ({path})")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
