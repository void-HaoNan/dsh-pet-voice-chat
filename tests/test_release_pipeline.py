# -*- coding: utf-8 -*-
"""发行流水线纯逻辑测试（不联网、不构建、不执行 CI）。

覆盖：
- ``scripts/gen_version_info.py``：版本单一来源 → PyInstaller VSVersionInfo；
- ``scripts/gen_update_manifest.py``：更新清单（镜像线路 / size / sha256）、
  ``--check`` 一致性、tag 与版本一致、``SHA256SUMS.txt``；
- ``packaging/frozen_selfcheck.py``：冻结进程内自检报告（import / 资源 / ffmpeg）；
- ``packaging/pet_entry*.py``：``--self-check`` 在 import ``pet.app`` 之前分流、
  静默卸载默认保留用户数据、正式版卸载接管旧变体数据目录。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
PACKAGING = REPO / "packaging"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def version_info_mod():
    return _load(SCRIPTS / "gen_version_info.py", "release_gen_version_info")


@pytest.fixture(scope="module")
def manifest_mod():
    return _load(SCRIPTS / "gen_update_manifest.py", "release_gen_update_manifest")


@pytest.fixture(scope="module")
def selfcheck_mod():
    return _load(PACKAGING / "frozen_selfcheck.py", "release_frozen_selfcheck")


def _make_root(tmp_path: Path, version: str = "0.1.0") -> Path:
    (tmp_path / "pet").mkdir(exist_ok=True)
    (tmp_path / "pet" / "__init__.py").write_text(
        f'# -*- coding: utf-8 -*-\n__version__ = \'{version}\'\n', encoding="utf-8")
    return tmp_path


# ------------------------------------------------------------------ 版本资源


class TestVersionInfo:
    def test_reads_single_source_version(self, version_info_mod, tmp_path):
        root = _make_root(tmp_path, "2.3.4")
        assert version_info_mod.read_version(root) == "2.3.4"

    def test_missing_version_raises(self, version_info_mod, tmp_path):
        (tmp_path / "pet").mkdir()
        (tmp_path / "pet" / "__init__.py").write_text("# no version here\n", encoding="utf-8")
        with pytest.raises(ValueError):
            version_info_mod.read_version(tmp_path)

    def test_version_tuple(self, version_info_mod):
        assert version_info_mod.version_tuple("0.1.0") == (0, 1, 0, 0)
        assert version_info_mod.version_tuple("v1.2.3") == (1, 2, 3, 0)
        assert version_info_mod.version_tuple("2.4.6-rc1") == (2, 4, 6, 0)
        assert version_info_mod.version_tuple("10") == (10, 0, 0, 0)

    def test_render_version_info_contains_expected_fields(self, version_info_mod):
        text = version_info_mod.render_version_info("0.1.0", exe_name="dsh-pet-voice-chat.exe")
        assert "VSVersionInfo(" in text
        assert "filevers=(0, 1, 0, 0)" in text
        assert "prodvers=(0, 1, 0, 0)" in text
        assert "StringStruct('FileVersion', '0.1.0')" in text
        assert "StringStruct('ProductVersion', '0.1.0')" in text
        assert "StringStruct('OriginalFilename', 'dsh-pet-voice-chat.exe')" in text
        assert "StringStruct('InternalName', 'dsh-pet-voice-chat')" in text
        assert "实时语音桌宠" in text

    def test_cli_prints_and_writes(self, version_info_mod, tmp_path, capsys):
        root = _make_root(tmp_path, "1.2.3")
        assert version_info_mod.main(["--root", str(root), "--print-version"]) == 0
        assert capsys.readouterr().out.strip() == "1.2.3"

        out = tmp_path / "build" / "version_info.txt"
        assert version_info_mod.main(["--root", str(root), "--output", str(out)]) == 0
        assert out.is_file()
        assert "StringStruct('FileVersion', '1.2.3')" in out.read_text(encoding="utf-8")

    def test_repo_version_is_semver(self, version_info_mod):
        version = version_info_mod.read_version(REPO)
        parts = version.split(".")
        assert len(parts) == 3 and all(part.isdigit() for part in parts), version


# ------------------------------------------------------------------ 更新清单


def _make_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist-onedir"
    dist.mkdir()
    (dist / "dsh-pet-voice-chat-setup.exe").write_bytes(b"installer-bytes" * 100)
    (dist / "dsh-pet-voice-chat-portable.zip").write_bytes(b"portable-bytes" * 200)
    return dist


class TestUpdateManifest:
    def test_build_manifest_registers_release_assets(self, manifest_mod, tmp_path):
        dist = _make_dist(tmp_path)
        manifest = manifest_mod.build_manifest(
            dist_dir=dist, version="0.1.0", tag="v0.1.0", notes="hello")
        assert manifest["version"] == "0.1.0"
        assert manifest["html_url"] == "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/tag/v0.1.0"
        assert manifest["notes"] == "hello"
        assets = manifest["assets"]
        assert set(assets) == {"dsh-pet-voice-chat-setup.exe", "dsh-pet-voice-chat-portable.zip"}
        installer = assets["dsh-pet-voice-chat-setup.exe"]
        assert installer["kind"] == "installer" and installer["variant"] == "release"
        assert installer["platform"] == "windows"
        assert installer["size"] == (dist / "dsh-pet-voice-chat-setup.exe").stat().st_size
        assert len(installer["sha256"]) == 64
        # 第一条是 GitHub 正式地址，其后是镜像（内容身份由 sha256 兜底）
        assert installer["urls"][0] == (
            "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v0.1.0/"
            "dsh-pet-voice-chat-setup.exe")
        assert all(url.startswith("https://") for url in installer["urls"])
        assert len(installer["urls"]) == 1 + len(manifest_mod.MIRROR_PREFIXES)
        assert assets["dsh-pet-voice-chat-portable.zip"]["kind"] == "portable"

    def test_build_manifest_requires_installer(self, manifest_mod, tmp_path):
        dist = tmp_path / "dist-onedir"
        dist.mkdir()
        (dist / "dsh-pet-voice-chat-portable.zip").write_bytes(b"zip")
        with pytest.raises(FileNotFoundError):
            manifest_mod.build_manifest(dist_dir=dist, version="0.1.0", tag="v0.1.0")

    def test_check_manifest_detects_mismatches(self, manifest_mod, tmp_path):
        dist = _make_dist(tmp_path)
        manifest = manifest_mod.build_manifest(dist_dir=dist, version="0.1.0", tag="v0.1.0")
        assert manifest_mod.check_manifest(manifest, version="0.1.0", dist_dir=dist) == []

        assert manifest_mod.check_manifest(manifest, version="0.2.0", dist_dir=dist)
        # 产物被改动：sha256 与大小都对不上
        (dist / "dsh-pet-voice-chat-setup.exe").write_bytes(b"tampered")
        problems = manifest_mod.check_manifest(manifest, version="0.1.0", dist_dir=dist)
        assert any("sha256" in item for item in problems)
        assert any("大小" in item for item in problems)

    def test_check_tag_matches_version(self, manifest_mod):
        assert manifest_mod.check_tag("v0.1.0", "0.1.0") == []
        assert manifest_mod.check_tag("refs/tags/v0.1.0", "0.1.0") == []
        assert manifest_mod.check_tag("v0.2.0", "0.1.0")
        assert manifest_mod.check_tag("main", "0.1.0") == [], "分支名不是发布 tag，忽略"

    def test_sha256sums_matches_manifest(self, manifest_mod, tmp_path):
        dist = _make_dist(tmp_path)
        manifest = manifest_mod.build_manifest(dist_dir=dist, version="0.1.0", tag="v0.1.0")
        path = manifest_mod.write_sha256sums(manifest, dist)
        text = path.read_text(encoding="utf-8")
        for name, item in manifest["assets"].items():
            assert f"{item['sha256']}  {name}" in text
        assert manifest_mod.check_sha256sums(manifest, dist) == []

        path.write_text("0" * 64 + "  dsh-pet-voice-chat-setup.exe\n", encoding="utf-8")
        problems = manifest_mod.check_sha256sums(manifest, dist)
        assert any("SHA256SUMS.txt" in item for item in problems)
        path.unlink()
        assert any("缺少校验和文件" in item for item in manifest_mod.check_sha256sums(manifest, dist))

    def test_cli_write_then_check_roundtrip(self, manifest_mod, tmp_path, capsys):
        root = _make_root(tmp_path, "0.3.0")
        dist = _make_dist(tmp_path)
        manifest_path = tmp_path / "update.json"

        code = manifest_mod.main([
            "--root", str(root), "--dist", str(dist), "--write",
            "--tag", "v0.3.0", "--notes", "release notes", "--output", str(manifest_path),
        ])
        assert code == 0
        written = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert written["version"] == "0.3.0"
        assert written["notes"] == "release notes"
        assert (dist / "SHA256SUMS.txt").is_file()

        code = manifest_mod.main([
            "--root", str(root), "--dist", str(dist), "--check", "--output", str(manifest_path),
        ])
        assert code == 0

        # tag 与版本不一致：--write 直接拒绝，不产出清单
        assert manifest_mod.main([
            "--root", str(root), "--dist", str(dist), "--write",
            "--tag", "v9.9.9", "--output", str(tmp_path / "bad.json"),
        ]) == 1
        assert not (tmp_path / "bad.json").exists()

        # --check-tag：tag 与版本不一致退出 1
        assert manifest_mod.main(["--root", str(root), "--check-tag", "v9.9.9"]) == 1
        assert manifest_mod.main(["--root", str(root), "--check-tag", "v0.3.0"]) == 0

        # 产物被改动后 --check 必须失败
        (dist / "dsh-pet-voice-chat-setup.exe").write_bytes(b"changed")
        assert manifest_mod.main([
            "--root", str(root), "--dist", str(dist), "--check", "--output", str(manifest_path),
        ]) == 1

    def test_cli_print_version(self, manifest_mod, tmp_path, capsys):
        root = _make_root(tmp_path, "0.9.1")
        assert manifest_mod.main(["--root", str(root), "--print-version"]) == 0
        assert capsys.readouterr().out.strip() == "0.9.1"


# ------------------------------------------------------------------ 冻结自检


def _make_selfcheck_root(tmp_path: Path, mod) -> Path:
    root = tmp_path / "bundle"
    root.mkdir()
    for relative in mod.REQUIRED_RESOURCE_FILES:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    for relative, suffixes in mod.DIR_REQUIRED_SUFFIXES.items():
        target = root / relative
        target.mkdir(parents=True, exist_ok=True)
        (target / ("sample" + suffixes[0])).write_bytes(b"x")
    return root


def _fake_importer(failing: tuple[str, ...] = ()):
    def importer(name: str):
        if name in failing:
            raise ImportError(f"cannot import {name}")
        return SimpleNamespace(__name__=name, __version__="1.0.0")

    return importer


class TestFrozenSelfCheck:
    def test_report_ok_when_imports_and_resources_present(self, selfcheck_mod, tmp_path, monkeypatch):
        monkeypatch.setattr(selfcheck_mod, "_check_tools", lambda imports: {"ffmpeg": {"ok": True}})
        root = _make_selfcheck_root(tmp_path, selfcheck_mod)
        report = selfcheck_mod.build_report(root=root, importer=_fake_importer())
        assert report["ok"] is True
        assert set(report["imports"]) >= set(selfcheck_mod.SELF_CHECK_MODULES)
        assert all(item["ok"] for item in report["imports"].values())
        assert all(item["ok"] for item in report["resources"].values())
        assert report["version"], "报告应带应用版本"

    def test_import_failure_marks_report_failed(self, selfcheck_mod, tmp_path, monkeypatch):
        monkeypatch.setattr(selfcheck_mod, "_check_tools", lambda imports: {"ffmpeg": {"ok": True}})
        root = _make_selfcheck_root(tmp_path, selfcheck_mod)
        report = selfcheck_mod.build_report(root=root, importer=_fake_importer(failing=("keyring",)))
        assert report["ok"] is False
        assert report["imports"]["keyring"]["ok"] is False
        assert "ImportError" in report["imports"]["keyring"]["error"]
        assert report["imports"]["aiohttp"]["ok"] is True

    def test_missing_or_empty_resource_marks_report_failed(self, selfcheck_mod, tmp_path, monkeypatch):
        monkeypatch.setattr(selfcheck_mod, "_check_tools", lambda imports: {"ffmpeg": {"ok": True}})
        root = _make_selfcheck_root(tmp_path, selfcheck_mod)
        (root / "LICENSE").write_bytes(b"")
        report = selfcheck_mod.build_report(root=root, importer=_fake_importer())
        assert report["ok"] is False
        assert report["resources"]["LICENSE"]["ok"] is False

        (root / "LICENSE").write_bytes(b"MIT")
        for item in (root / "resources" / "rapidocr_models").iterdir():
            item.unlink()
        report = selfcheck_mod.build_report(root=root, importer=_fake_importer())
        assert report["ok"] is False
        assert report["resources"]["resources/rapidocr_models"]["ok"] is False

    def test_ffmpeg_check_without_imageio_ffmpeg(self, selfcheck_mod):
        tools = selfcheck_mod._check_tools({"imageio_ffmpeg": {"ok": False}})
        assert tools["ffmpeg"]["ok"] is False

    def test_run_self_check_writes_report_and_sets_exit_code(self, selfcheck_mod, tmp_path, monkeypatch):
        monkeypatch.setattr(selfcheck_mod, "_check_tools", lambda imports: {"ffmpeg": {"ok": True}})
        root = _make_selfcheck_root(tmp_path, selfcheck_mod)
        out = tmp_path / "reports" / "selfcheck.json"
        emitted = []
        code = selfcheck_mod.run_self_check(
            ["--self-check", "--self-check-out", str(out)],
            root=root, importer=_fake_importer(), emit=emitted.append)
        assert code == 0
        report = json.loads(out.read_text(encoding="utf-8"))
        assert report["ok"] is True
        assert emitted and json.loads(emitted[0])["ok"] is True

        failing = selfcheck_mod.run_self_check(
            ["--self-check"], root=root, importer=_fake_importer(failing=("PIL",)),
            emit=lambda _text: None)
        assert failing == 1


# ------------------------------------------------------------------ 冻结入口


@pytest.mark.parametrize("entry", [PACKAGING / "pet_entry.py", PACKAGING / "pet_entry_no_chat.py"],
                         ids=lambda p: p.name)
class TestFrozenEntry:
    def test_self_check_routes_before_app_import(self, entry):
        source = entry.read_text(encoding="utf-8")
        assert '"--self-check" in sys.argv' in source
        assert "from frozen_selfcheck import run_self_check" in source
        app_import = source.index("from pet.app import main")
        assert source.index('"--self-check" in sys.argv') < app_import, (
            "--self-check 必须在 import pet.app 之前分流（否则会拉起 Qt/托盘）")

    def test_silent_uninstall_keeps_data_without_prompt(self, entry, tmp_path):
        module = _load(entry, "release_entry_" + entry.stem)
        base = tmp_path / "appdata"
        data = base / "dsh-pet-voice-chat"
        data.mkdir(parents=True)
        (data / "config.json").write_text("{}", encoding="utf-8")
        log_dir = tmp_path / "logs"

        def _must_not_prompt(*_args, **_kwargs):
            raise AssertionError("DSH_PET_UNINSTALL_SILENT=1 时不得弹交互确认")

        code = module._run_uninstall_data(
            [], env={"APPDATA": str(base), "DSH_PET_UNINSTALL_SILENT": "1"},
            prompt=_must_not_prompt, log_dir=log_dir, base=base)
        assert code == 0
        assert (data / "config.json").is_file(), "静默卸载默认保留用户数据"
        log = (log_dir / "dsh-pet-voice-chat-uninstall-data.log").read_text(encoding="utf-8")
        assert "action=keep" in log

    def test_release_uninstall_targets_include_old_variant_dirs(self, entry, tmp_path):
        module = _load(entry, "release_entry_" + entry.stem)
        base = tmp_path / "appdata"
        old_variant = base / "dsh-pet-voice-chat-webm-chat"
        old_variant.mkdir(parents=True)
        old_legacy = base / "dsh-pet-standalone"
        old_legacy.mkdir(parents=True)

        targets = module._uninstall_data_targets(
            env={"APPDATA": str(base)}, base=base)
        assert base / "dsh-pet-voice-chat" in targets
        assert old_variant in targets, "正式版卸载要接管旧 webm-chat 数据目录"
        assert old_legacy in targets


# ------------------------------------------------------------------ 版本一致


class TestInstallerLanguageFile:
    def test_chinese_translation_is_vendored_and_referenced(self):
        """安装器中文语言文件必须随仓：官方 Inno 不自带 ChineseSimplified.isl。

        只写 ``compiler:Languages\\ChineseSimplified.isl`` 在干净构建机 / CI（标准
        Inno Setup 安装）上会 ``Couldn't open include file`` 编译失败。
        """
        iss = (REPO / "packaging" / "dsh-pet-voice-chat.iss").read_text(encoding="utf-8")
        live = "\n".join(line for line in iss.splitlines() if not line.lstrip().startswith(";"))
        assert "compiler:Languages\\ChineseSimplified.isl" not in live, (
            "注释里可以解释旧写法，但生效的 MessagesFile 不能再指向 compiler:Languages"
        )
        assert "{#SourcePath}\\ChineseSimplified.isl" in live
        isl = REPO / "packaging" / "ChineseSimplified.isl"
        assert isl.is_file(), "缺 packaging/ChineseSimplified.isl"
        text = isl.read_text(encoding="utf-8-sig")
        assert len(text) > 10000 and "[LangOptions]" in text


class TestInstallerVersionDefault:
    def test_iss_default_version_matches_pet_version(self):
        """升版本时 `.iss` 默认值必须与 `pet/__init__.py` 同步。

        `scripts/audit_dist.py` 的 `version.consistency` 门要求两处一致（安装器
        实际版本由 `build_release.ps1` 的 `/DMyAppVersion` 注入）；这里把漂移挡在
        PR 阶段，而不是等到发布构建才红。
        """
        import re

        pet_text = (REPO / "pet" / "__init__.py").read_text(encoding="utf-8")
        pet_version = re.search(r"^__version__\s*=\s*['\"]([^'\"]+)['\"]", pet_text, re.M).group(1)
        iss_text = (REPO / "packaging" / "dsh-pet-voice-chat.iss").read_text(encoding="utf-8")
        iss_version = re.search(r'#define\s+MyAppVersion\s+"([^"]+)"', iss_text).group(1)
        assert iss_version == pet_version, (
            f".iss 默认版本 {iss_version} 与 pet/__init__.py {pet_version} 不一致；升版本时两处同步"
        )
