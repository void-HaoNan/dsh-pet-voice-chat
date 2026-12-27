# -*- coding: utf-8 -*-
"""正式名 dsh-pet-voice-chat：旧名（dsh-pet-standalone）数据目录迁移与兼容兜底（2026-12-25）。

覆盖：
- APPDATA 旧目录整目录迁移到新名 + 旧路径留目录联接（外部插件按旧名硬编码路径仍可用）；
- LOCALAPPDATA 旧目录（模型/插件）同样迁移；
- 新目录已存在时绝不覆盖，Config 退回复制 config.json 与 sessions/；
- 变体目录名映射（dsh-pet-voice-chat-webm-chat → dsh-pet-standalone-webm-chat）；
- 自启清理列表同时认识新旧名；
- keyring 凭据命名空间刻意保留旧名（改名会让已存 API Key 全部读不到）。
"""
from __future__ import annotations

import json
import os
import sys

from pet import autostart, config as config_mod


def _is_alias(path) -> bool:
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction and isjunction(path))


def test_legacy_appdata_dir_is_moved_with_alias(tmp_path):
    legacy = tmp_path / "dsh-pet-standalone"
    (legacy / "sessions").mkdir(parents=True)
    (legacy / "config.json").write_text(json.dumps({"pet_volume": 33}), encoding="utf-8")
    (legacy / "sessions" / "s.json").write_text("{}", encoding="utf-8")
    (legacy / "memory.db").write_bytes(b"db")

    moved = config_mod.migrate_legacy_appdata_dirs(base=tmp_path, app_dir_name="dsh-pet-voice-chat")

    new_dir = tmp_path / "dsh-pet-voice-chat"
    assert moved is True
    assert (new_dir / "config.json").is_file()
    assert (new_dir / "sessions" / "s.json").is_file()
    assert (new_dir / "memory.db").read_bytes() == b"db"
    if sys.platform == "win32":
        assert _is_alias(legacy), "旧路径应保留指向新目录的目录联接"
        assert (legacy / "config.json").is_file(), "旧路径仍可读"
    cfg = config_mod.Config(base=tmp_path)
    assert cfg.dir == new_dir
    assert cfg.data["pet_volume"] == 33


def test_legacy_local_dir_is_moved_with_alias(tmp_path):
    legacy = tmp_path / "dsh-pet-standalone"
    (legacy / "plugins" / "demo").mkdir(parents=True)
    (legacy / "plugins" / "demo" / "manifest.json").write_text("{}", encoding="utf-8")
    (legacy / "models").mkdir()

    moved = config_mod.migrate_legacy_local_dirs(app_dir_name="dsh-pet-voice-chat", base=tmp_path)

    new_dir = tmp_path / "dsh-pet-voice-chat"
    assert moved is True
    assert (new_dir / "plugins" / "demo" / "manifest.json").is_file()
    assert (new_dir / "models").is_dir()
    if sys.platform == "win32":
        assert _is_alias(legacy)


def test_migration_skips_when_new_dir_exists(tmp_path):
    legacy = tmp_path / "dsh-pet-standalone"
    legacy.mkdir()
    (legacy / "config.json").write_text("{}", encoding="utf-8")
    new_dir = tmp_path / "dsh-pet-voice-chat"
    new_dir.mkdir()
    (new_dir / "keep.txt").write_text("new", encoding="utf-8")

    assert config_mod.migrate_legacy_appdata_dirs(base=tmp_path, app_dir_name="dsh-pet-voice-chat") is False
    assert config_mod.migrate_legacy_local_dirs(app_dir_name="dsh-pet-voice-chat", base=tmp_path) is False
    assert (new_dir / "keep.txt").read_text(encoding="utf-8") == "new"
    assert not (new_dir / "config.json").exists()


def test_config_fallback_copies_when_new_dir_already_created(tmp_path):
    """新目录已被提前创建（如门锁文件）时，Config 兜底复制 config.json 与 sessions/。"""
    legacy = tmp_path / "dsh-pet-standalone"
    (legacy / "sessions").mkdir(parents=True)
    (legacy / "config.json").write_text(json.dumps({"pet_volume": 42}), encoding="utf-8")
    (legacy / "sessions" / "s.json").write_text("{}", encoding="utf-8")
    (legacy / "memory.db").write_bytes(b"mem")
    new_dir = tmp_path / "dsh-pet-voice-chat"
    new_dir.mkdir()
    (new_dir / "overlay-instance.lock").write_text("pid", encoding="utf-8")

    cfg = config_mod.Config(base=tmp_path)

    assert cfg.data["pet_volume"] == 42
    assert (new_dir / "config.json").is_file()
    assert (new_dir / "sessions" / "s.json").is_file()
    assert (new_dir / "memory.db").read_bytes() == b"mem"
    assert (new_dir / "overlay-instance.lock").is_file()
    assert (legacy / "config.json").is_file(), "兜底复制不删除旧目录"


def test_variant_legacy_dir_names():
    # 正式发行收口后，正式名还要接管旧 webm-chat 安装包留下的带后缀目录
    assert config_mod.legacy_app_dir_names("dsh-pet-voice-chat") == (
        "dsh-pet-voice-chat-webm-chat",
        "dsh-pet-standalone-webm-chat",
        "dsh-pet-standalone",
    )
    assert config_mod.legacy_app_dir_names("dsh-pet-voice-chat-webm-chat") == (
        "dsh-pet-standalone-webm-chat",
        "dsh-pet-standalone",
    )


def test_release_dir_takes_over_old_variant_data_dir(tmp_path):
    """正式名首次启动：接管旧 webm-chat 安装包留下的带后缀数据目录。"""
    legacy = tmp_path / "dsh-pet-voice-chat-webm-chat"
    (legacy / "sessions").mkdir(parents=True)
    (legacy / "config.json").write_text(json.dumps({"pet_volume": 7}), encoding="utf-8")
    (legacy / "sessions" / "s.json").write_text("{}", encoding="utf-8")

    moved = config_mod.migrate_legacy_appdata_dirs(base=tmp_path, app_dir_name="dsh-pet-voice-chat")

    new_dir = tmp_path / "dsh-pet-voice-chat"
    assert moved is True
    assert (new_dir / "config.json").is_file()
    assert (new_dir / "sessions" / "s.json").is_file()
    if sys.platform == "win32":
        assert _is_alias(legacy), "旧变体目录应保留指向新目录的联接"
    cfg = config_mod.Config(base=tmp_path)
    assert cfg.dir == new_dir
    assert cfg.data["pet_volume"] == 7


def test_autostart_known_value_names_cover_legacy_and_new():
    assert autostart.VALUE_NAME == config_mod.APP_DIR_NAME == "dsh-pet-voice-chat"
    names = set(autostart.KNOWN_VALUE_NAMES)
    assert {"dsh-pet-voice-chat", "dsh-pet-voice-chat-webm-chat"} <= names
    assert {"dsh-pet-standalone", "dsh-pet-standalone-webm-chat"} <= names


def test_keyring_service_namespace_kept_legacy():
    """凭据命名空间刻意保留旧名，避免已存 API Key 失效。"""
    from pet.chat.models import SecretStore
    from pet.tts_secrets import SERVICE_NAME

    assert SERVICE_NAME == "dsh-pet-standalone"
    assert SecretStore().service_name == "dsh-pet-standalone"
