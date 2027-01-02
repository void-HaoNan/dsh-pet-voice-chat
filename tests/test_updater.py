# -*- coding: utf-8 -*-
"""检查更新模块测试。"""

import json
import os
from types import SimpleNamespace

from pet import updater


def _ns_shim(real, **overrides):
    """模块命名空间垫片：显式给出的成员覆盖，其余全部转发给真模块。

    用法是 ``monkeypatch.setattr(updater, 'os', _ns_shim(os, name='nt'))``——只换
    **被测模块里那个名字的绑定**。若写成 ``setattr(updater.os, 'name', …)``，改的
    其实是**全局** os 模块：pathlib 的平台分派只看全局 ``os.name``，窗口期里 pytest
    生成失败报告时会抛 ``NotImplementedError: cannot instantiate …Path``，整场
    INTERNALERROR。转发而不是只给 ``name``，是因为同一窗口里被测模块的其它 ``os``
    成员（``PathLike`` / ``environ`` …）仍要能用。
    """
    class _Shim(SimpleNamespace):
        def __getattr__(self, item):
            return getattr(real, item)

    return _Shim(**overrides)


def test_version_parts_and_is_newer():
    assert updater.version_parts("v3.0.1") == [3, 0, 1]
    assert updater.version_parts("3.0.0") == [3, 0, 0]
    assert updater.version_parts("v10.2") > updater.version_parts("v9.9.9")
    assert updater.version_parts("v3.0.0-beta") == [3, 0, 0]
    assert updater.is_newer("v3.0.1", "3.0.0") is True
    assert updater.is_newer("v3.0.0", "3.0.0") is False
    assert updater.is_newer("v2.9", "3.0.0") is False


def test_latest_release_parses_github_api(monkeypatch):
    import io

    def fake_ok(*args, **kwargs):
        body = json.dumps({
            "tag_name": "v3.0.1",
            "html_url": "https://github.com/x/releases",
            "body": "release notes",
            "assets": [
                {"name": "a-setup.exe", "browser_download_url": "https://dl/a-setup.exe"},
            ],
        }).encode()
        return io.BytesIO(body)

    monkeypatch.setattr(updater, "trusted_urlopen", fake_ok)
    release = updater.latest_release()
    assert release["version"] == "3.0.1"  # v 前缀被剥离
    assert release["notes"] == "release notes"
    assert release["assets"]["a-setup.exe"] == "https://dl/a-setup.exe"


def test_latest_release_falls_back_to_update_json(monkeypatch):
    """GitHub API 不可达时回退 jsDelivr 上的 update.json。"""
    import io
    import urllib.error

    calls = []

    def fake_urlopen(request, *args, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        calls.append(url)
        if url == updater.RELEASE_API:
            raise urllib.error.URLError("blocked")
        # update.json 镜像
        body = json.dumps({
            "version": "3.0.1",
            "html_url": "https://github.com/x/releases",
            "notes": "cdn notes",
            "assets": {"a-setup.exe": "https://cdn/a-setup.exe"},
        }).encode()
        return io.BytesIO(body)

    monkeypatch.setattr(updater, "trusted_urlopen", fake_urlopen)
    release = updater.latest_release()
    assert release is not None
    assert release["version"] == "3.0.1"
    assert release["notes"] == "cdn notes"
    assert release["assets"]["a-setup.exe"] == "https://cdn/a-setup.exe"
    assert updater.RELEASE_API in calls[0]
    assert calls[0] == updater.RELEASE_API


def test_latest_release_all_sources_fail(monkeypatch):
    import urllib.error

    def fake_fail(*args, **kwargs):
        raise urllib.error.URLError("boom")

    monkeypatch.setattr(updater, "trusted_urlopen", fake_fail)
    assert updater.latest_release() is None


def test_config_persists_auto_hide(tmp_path):
    """全屏自动隐藏开关必须能持久化（回归：_load 白名单漏键）。"""
    from pet.config import Config

    cfg = Config(tmp_path)
    assert cfg.get("auto_hide_fullscreen", True) is True  # 默认开启
    cfg.set("auto_hide_fullscreen", False)
    cfg.save()

    reloaded = Config(tmp_path)
    assert reloaded.get("auto_hide_fullscreen", True) is False


def test_config_persists_click_behavior_keys(tmp_path):
    """点击行为（自言自语）与音效开关持久化。

    两键都是**每宠键**：真值在 ``config-slot-0.json``，生产里由 slot0 的路由视图读写。
    """
    from pet.config import Config
    from pet.settings_slot_config import route_settings_config

    def slot0():
        return route_settings_config(Config(base=tmp_path, instance_id="slot-0"))

    cfg = slot0()
    cfg.set("click_sound_enabled", False)
    cfg.set("click_show_self_talk", True)
    assert cfg.save() is True

    reloaded = slot0()
    assert reloaded.get("click_sound_enabled", True) is False
    assert reloaded.get("click_show_self_talk", False) is True



def test_structured_manifest_keeps_mirrors_and_integrity_fields(monkeypatch):
    import io

    def fake_ok(*args, **kwargs):
        body = json.dumps({
            "version": "4.3.0",
            "assets": {
                "dsh-pet-voice-chat-webm-chat-setup.exe": {
                    "fileName": "dsh-pet-voice-chat-webm-chat-setup.exe",
                    "urls": [
                        "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.3.0/a.exe",
                        "https://cdn.jsdelivr.net/gh/void-HaoNan/dsh-pet-voice-chat@v4.3.0/a.exe",
                    ],
                    "size": 123,
                    "sha256": "A" * 64,
                    "platform": "windows",
                    "kind": "installer",
                },
            },
        }).encode()
        return io.BytesIO(body)

    monkeypatch.setattr(updater, "trusted_urlopen", fake_ok)
    release = updater.latest_release()
    detail = release["asset_details"]["dsh-pet-voice-chat-webm-chat-setup.exe"]
    assert detail["urls"][1].startswith("https://cdn.jsdelivr.net")
    assert detail["size"] == 123
    assert detail["sha256"] == "a" * 64


def test_download_asset_verifies_size_and_sha256(tmp_path, monkeypatch):
    import hashlib

    payload = b"installer-payload"
    digest = hashlib.sha256(payload).hexdigest()

    class Response:
        headers = {"Content-Length": str(len(payload))}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size=-1):
            nonlocal payload
            chunk, payload = payload, b""
            return chunk

    monkeypatch.setattr(
        updater,
        "trusted_urlopen",
        lambda *args, **kwargs: Response(),
    )
    path = updater.download_asset(
        {
            "name": "dsh-pet-voice-chat-webm-chat-setup.exe",
            "urls": ["https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.3.0/a.exe"],
            "size": len(b"installer-payload"),
            "sha256": digest,
        },
        tmp_path,
    )
    assert path.read_bytes() == b"installer-payload"


def test_download_asset_rejects_untrusted_origin(tmp_path):
    import pytest

    with pytest.raises(RuntimeError, match="untrusted URL"):
        updater.download_asset(
            {"name": "a.exe", "urls": ["http://evil.example/a.exe"]},
            tmp_path,
        )


def test_select_windows_installer_supports_legacy_and_structured_assets(monkeypatch):
    monkeypatch.setattr(updater, "os", _ns_shim(os, name="nt"))
    release = {
        "assets": {"dsh-pet-voice-chat-webm-setup.exe": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.3.0/a.exe"},
        "asset_details": {},
    }
    asset = updater.select_windows_installer(release, include_chat=False)
    assert asset["name"] == "dsh-pet-voice-chat-webm-setup.exe"
    assert asset["urls"]


def test_select_windows_installer_prefers_release_asset_name(monkeypatch):
    """正式发行资产名 dsh-pet-voice-chat-setup.exe 优先于旧变体名。"""
    monkeypatch.setattr(updater, "os", _ns_shim(os, name="nt"))
    release = {
        "assets": {
            "dsh-pet-voice-chat-webm-chat-setup.exe": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.4.0/old.exe",
            "dsh-pet-voice-chat-setup.exe": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.4.0/new.exe",
        },
        "asset_details": {},
    }
    asset = updater.select_windows_installer(release)
    assert asset["name"] == "dsh-pet-voice-chat-setup.exe"
    assert asset["urls"][0].endswith("/new.exe")


def test_select_windows_installer_structured_release_asset_wins(monkeypatch):
    monkeypatch.setattr(updater, "os", _ns_shim(os, name="nt"))
    release = updater._release_from_payload({
        "version": "4.4.0",
        "assets": {
            "dsh-pet-voice-chat-webm-chat-setup.exe": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.4.0/old.exe",
            "dsh-pet-voice-chat-setup.exe": {
                "urls": ["https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.4.0/dsh-pet-voice-chat-setup.exe"],
                "size": 123,
                "sha256": "a" * 64,
            },
        },
    })
    asset = updater.select_windows_installer(release)
    assert asset["name"] == "dsh-pet-voice-chat-setup.exe"
    assert asset["sha256"] == "a" * 64
    assert asset["urls"][0].endswith("/dsh-pet-voice-chat-setup.exe")


def test_select_windows_installer_falls_back_to_legacy_chat_asset(monkeypatch):
    """过渡期：新客户端仍能发现只有旧资产名的发布。"""
    monkeypatch.setattr(updater, "os", _ns_shim(os, name="nt"))
    release = {
        "assets": {
            "dsh-pet-voice-chat-webm-chat-setup.exe": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.3.0/old.exe",
        },
        "asset_details": {},
    }
    asset = updater.select_windows_installer(release, include_chat=True)
    assert asset["name"] == "dsh-pet-voice-chat-webm-chat-setup.exe"


def test_select_windows_installer_no_chat_never_gets_chat_installer(monkeypatch):
    """no-chat 构建不得被推带聊天的正式安装包。"""
    monkeypatch.setattr(updater, "os", _ns_shim(os, name="nt"))
    release = {
        "assets": {
            "dsh-pet-voice-chat-setup.exe": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v4.4.0/new.exe",
        },
        "asset_details": {},
    }
    assert updater.select_windows_installer(release, include_chat=False) is None


def test_repo_points_to_dsh_pet_voice_chat():
    assert updater.REPO == "void-HaoNan/dsh-pet-voice-chat"
    assert updater.REPO_URL == "https://github.com/void-HaoNan/dsh-pet-voice-chat"
    assert updater.RELEASE_API == "https://api.github.com/repos/void-HaoNan/dsh-pet-voice-chat/releases/latest"
    assert updater._UPDATE_JSON_URLS
    for url in updater._UPDATE_JSON_URLS:
        assert "void-HaoNan/dsh-pet-voice-chat" in url
        assert "MerZlin" not in url
    # 仓库默认分支是 master：jsDelivr 的 @main 会 404（2026-12-27 实测），必须用 @master
    assert all(
        url.endswith(("/master/update.json", "@master/update.json"))
        for url in updater._UPDATE_JSON_URLS
    )
    assert not any("@main/" in url for url in updater._UPDATE_JSON_URLS)


def test_trusted_url_only_accepts_own_github_repo():
    assert updater._trusted_https_url(
        "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v1.0.2/a.exe"
    ) is True
    assert updater._trusted_https_url(
        "https://github.com/MerZlin/dsh-pet-indesktop/releases/download/v4.3.0/a.exe"
    ) is False


def test_latest_release_no_published_release_is_graceful(monkeypatch):
    """本仓尚无 release（所有源 404）时返回「当前已是最新」，不报错、不指向上游。"""
    import urllib.error

    calls = []

    def fake_404(request, *args, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        calls.append(url)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(updater, "trusted_urlopen", fake_404)
    release = updater.latest_release()
    assert release is not None
    assert release["version"] == updater.APP_VERSION
    assert updater.is_newer(release["version"]) is False
    assert release["html_url"] == updater.REPO_URL
    assert release["assets"] == {}
    assert calls[0] == updater.RELEASE_API
    assert all("MerZlin" not in url for url in calls)


def test_trusted_url_rejects_repo_substring_bypass():
    assert updater._trusted_https_url(
        "https://github.com/attacker/void-HaoNan/dsh-pet-voice-chat/releases/download/v1/a.exe"
    ) is False


def test_download_asset_switches_mirror_on_http_exception(tmp_path, monkeypatch):
    import hashlib
    import http.client

    payload = b"installer-payload"
    digest = hashlib.sha256(payload).hexdigest()

    class Response:
        headers = {"Content-Length": str(len(payload))}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size=-1):
            nonlocal payload
            chunk, payload = payload, b""
            return chunk

    first = "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/download/v1/a.exe"
    second = "https://cdn.jsdelivr.net/gh/void-HaoNan/dsh-pet-voice-chat@v1/a.exe"

    def fake_urlopen(req, *args, **kwargs):
        url = getattr(req, "full_url", str(req))
        if url == first:
            raise http.client.IncompleteRead(b"")
        return Response()

    monkeypatch.setattr(updater, "trusted_urlopen", fake_urlopen)
    path = updater.download_asset(
        {
            "name": "dsh-pet-voice-chat-webm-chat-setup.exe",
            "urls": [first, second],
            "size": len(b"installer-payload"),
            "sha256": digest,
        },
        tmp_path,
    )
    assert path.read_bytes() == b"installer-payload"
    assert not (tmp_path / (path.name + ".part")).exists()


def test_quark_pan_url_is_owned_and_tools_links_sync_and_cache(tmp_path, monkeypatch):
    """夸克网盘默认指向作者专属链接；update.json 的 links 可实时同步并持久化。"""
    import io

    assert updater.QUARK_PAN_URL == "https://pan.quark.cn/s/4a7147c3e6e6?pwd=Y9mg"
    assert updater.get_tools_link("quark_pan_url").startswith("https://pan.quark.cn/")
    assert updater.get_tools_link("github_url") == updater.REPO_URL

    # 校验远端拉取带 no-cache 且能同步 links
    seen_headers = []

    def fake_urlopen(req, *args, **kwargs):
        seen_headers.append(dict(req.header_items()))
        body = json.dumps({
            "version": "0.1.3",
            "html_url": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/tag/v0.1.3",
            "links": {
                "quark_pan_url": "https://pan.quark.cn/s/new-live-link?pwd=ABCD",
                "github_url": "https://github.com/void-HaoNan/dsh-pet-voice-chat",
                "deepseek_web_url": "http://insecure.example.com",  # 非 https 应被忽略
            },
            "assets": {},
        }).encode("utf-8")
        return io.BytesIO(body)

    monkeypatch.setattr(updater, "trusted_urlopen", fake_urlopen)
    try:
        links = updater.refresh_tools_links(cache_dir=tmp_path)
        assert links["quark_pan_url"] == "https://pan.quark.cn/s/new-live-link?pwd=ABCD"
        assert links["deepseek_web_url"] == "https://chat.deepseek.com/"
        assert any(
            h.get("Cache-control") == "no-cache" or h.get("Cache-Control") == "no-cache"
            for h in seen_headers
        )
        # 重置内存后可从本地缓存恢复
        updater.sync_tools_links(updater.DEFAULT_TOOLS_LINKS)
        assert updater.get_tools_link("quark_pan_url") == updater.QUARK_PAN_URL
        loaded = updater.load_tools_links_cache(tmp_path)
        assert loaded["quark_pan_url"] == "https://pan.quark.cn/s/new-live-link?pwd=ABCD"
    finally:
        updater.sync_tools_links(updater.DEFAULT_TOOLS_LINKS)


def test_gen_update_manifest_includes_tools_links(tmp_path):
    from scripts import gen_update_manifest as gum

    (tmp_path / gum.INSTALLER_NAME).write_bytes(b"fake-setup")
    manifest = gum.build_manifest(dist_dir=tmp_path, version="0.1.3", tag="v0.1.3")
    assert manifest["links"]["quark_pan_url"] == "https://pan.quark.cn/s/4a7147c3e6e6?pwd=Y9mg"
    assert manifest["links"]["github_url"] == "https://github.com/void-HaoNan/dsh-pet-voice-chat"
    assert gum.check_manifest(manifest, version="0.1.3", dist_dir=tmp_path) == []
