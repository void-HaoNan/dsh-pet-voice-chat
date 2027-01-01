# -*- coding: utf-8 -*-
"""插件宿主、安装器、设置弹窗与更新弹窗专项优化回归测试。"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from pet import plugin_host, updater
from pet.config import Config
from pet.plugin_host import (
    PluginHost,
    compute_plugin_sha256,
    manifest_signing_bytes,
)


def _ed_expand(seed: bytes) -> tuple[int, bytes]:
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def _ed_encode(point) -> bytes:
    p = plugin_host._ED_P
    x, y, z, _t = point
    zi = pow(z, p - 2, p)
    ax = x * zi % p
    ay = y * zi % p
    raw = bytearray(ay.to_bytes(32, "little"))
    raw[31] |= (ax & 1) << 7
    return bytes(raw)


def _ed_public_key(seed: bytes) -> bytes:
    a, _prefix = _ed_expand(seed)
    return _ed_encode(plugin_host._ed_mul(plugin_host._ED_BASE, a))


def _ed_sign(seed: bytes, message: bytes) -> bytes:
    a, prefix = _ed_expand(seed)
    pk = _ed_public_key(seed)
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % plugin_host._ED_L
    r_bytes = _ed_encode(plugin_host._ed_mul(plugin_host._ED_BASE, r))
    k = int.from_bytes(
        hashlib.sha512(r_bytes + pk + message).digest(), "little"
    ) % plugin_host._ED_L
    s = (r + k * a) % plugin_host._ED_L
    return r_bytes + s.to_bytes(32, "little")


def _make_signed_plugin_dir(
    root: Path,
    *,
    plugin_id: str = "demo-opt",
    version: str = "1.0.0",
    code: str,
    sign_seed: bytes,
) -> Path:
    plugin_dir = root / plugin_id / version
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.py").write_text(code, encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "id": plugin_id,
        "name": "优化测试插件",
        "version": version,
        "api_version": 1,
        "core_requires": ">=0.1.0,<1.0.0",
        "kind": "in_process",
        "entrypoint": "plugin.py",
        "capabilities": ["voice.external_input", "settings.domain"],
        "features": [
            {
                "id": "demo_feat",
                "name": "示例功能",
                "desc": "这是示例功能的详细说明",
                "default_enabled": True,
            },
        ],
        "license": {
            "type": "proprietary",
            "name": "Demo License 1.0",
            "trial_days": 7,
            "edition": "buyout",
            "includes_updates": "all",
        },
        "integrity": {"algorithm": "ed25519"},
    }
    manifest["integrity"]["sha256"] = compute_plugin_sha256(plugin_dir)
    manifest["integrity"]["signature"] = _ed_sign(
        sign_seed, manifest_signing_bytes(manifest)
    ).hex()
    (plugin_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return plugin_dir


def _zip_plugin_dir(plugin_dir: Path, zip_path: Path) -> Path:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(plugin_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(plugin_dir).as_posix())
    return zip_path


# ------------------------------------------------------------------ Host & Updater


def test_plugin_host_evicts_sys_modules_on_stop_and_reloads_new_code(tmp_path):
    seed = b"\x11" * 32
    public_key = _ed_public_key(seed).hex()
    plugins_dir = tmp_path / "plugins"
    state_path = tmp_path / "plugins.json"
    code_v1 = (
        "MARKER = 'v1'\n"
        "class _P:\n"
        "    def start(self, ctx):\n"
        "        self.ctx = ctx\n"
        "    def stop(self):\n"
        "        pass\n"
        "    def status(self):\n"
        "        return {'marker': MARKER}\n"
        "def create_plugin():\n"
        "    return _P()\n"
    )
    _make_signed_plugin_dir(
        plugins_dir, plugin_id="reload-demo", version="1.0.0",
        code=code_v1, sign_seed=seed,
    )
    host = PluginHost(
        plugins_dir=plugins_dir,
        state_path=state_path,
        data_dir=tmp_path / "plugin-data",
        public_key=public_key,
        core_version="0.1.0",
    )
    host.discover()
    assert host.enable("reload-demo", start=True) is True
    assert host.plugin_runtime_status("reload-demo")["marker"] == "v1"

    alias_prefix = host._records["reload-demo"].runtime.module_prefix
    assert alias_prefix
    assert any(k == alias_prefix or k.startswith(alias_prefix + ".") for k in sys.modules)

    host.stop_plugin("reload-demo")
    assert not any(k == alias_prefix or k.startswith(alias_prefix + ".") for k in sys.modules)

    # 覆盖同版本代码并重新签名，再启动应加载新代码而非旧 sys.modules 缓存
    code_v2 = code_v1.replace("MARKER = 'v1'", "MARKER = 'v2'")
    _make_signed_plugin_dir(
        plugins_dir, plugin_id="reload-demo", version="1.0.0",
        code=code_v2, sign_seed=seed,
    )
    host.discover()
    host.start_plugin("reload-demo")
    assert host.plugin_runtime_status("reload-demo")["marker"] == "v2"
    host.stop_all()


def test_plugin_host_start_does_not_deadlock_when_worker_reports_status(tmp_path):
    seed = b"\x22" * 32
    public_key = _ed_public_key(seed).hex()
    plugins_dir = tmp_path / "plugins"
    code = (
        "import threading\n"
        "class _Source:\n"
        "    def start(self, emit, status=None):\n"
        "        def _report():\n"
        "            if status:\n"
        "                status('connected', {'detail': 'ok'})\n"
        "        t = threading.Thread(target=_report)\n"
        "        t.start()\n"
        "        t.join(timeout=2.0)\n"
        "    def stop(self):\n"
        "        pass\n"
        "class _P:\n"
        "    def start(self, ctx):\n"
        "        ctx.register_source(_Source())\n"
        "    def stop(self):\n"
        "        pass\n"
        "def create_plugin():\n"
        "    return _P()\n"
    )
    _make_signed_plugin_dir(
        plugins_dir, plugin_id="no-deadlock", version="1.0.0",
        code=code, sign_seed=seed,
    )
    host = PluginHost(
        plugins_dir=plugins_dir,
        state_path=tmp_path / "plugins.json",
        data_dir=tmp_path / "plugin-data",
        public_key=public_key,
        core_version="0.1.0",
    )
    host.discover()
    done = threading.Event()
    errors: list[BaseException] = []

    def _run():
        try:
            host.enable("no-deadlock", start=True)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            done.set()

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    assert done.wait(timeout=3.0), "start_plugin 发生死锁"
    assert not errors
    status = host.plugin_status("no-deadlock")
    assert status["state"] == "running"
    rt = host.plugin_runtime_status("no-deadlock")
    assert rt["source"]["state"] == "connected"
    host.stop_all()


def test_plugin_host_restart_clears_fault_state_and_uninstall_keeps_data(tmp_path):
    seed = b"\x33" * 32
    public_key = _ed_public_key(seed).hex()
    plugins_dir = tmp_path / "plugins"
    flag = tmp_path / "allow_start.flag"
    code = (
        "from pathlib import Path\n"
        f"FLAG = Path({str(flag)!r})\n"
        "class _P:\n"
        "    def start(self, ctx):\n"
        "        if not FLAG.exists():\n"
        "            raise RuntimeError('boot failed')\n"
        "        self.ctx = ctx\n"
        "    def stop(self):\n"
        "        pass\n"
        "def create_plugin():\n"
        "    return _P()\n"
    )
    _make_signed_plugin_dir(
        plugins_dir, plugin_id="recover-demo", version="1.0.0",
        code=code, sign_seed=seed,
    )
    data_dir = tmp_path / "plugin-data"
    host = PluginHost(
        plugins_dir=plugins_dir,
        state_path=tmp_path / "plugins.json",
        data_dir=data_dir,
        public_key=public_key,
        core_version="0.1.0",
        fault_threshold=1,
    )
    host.discover()
    host.enable("recover-demo", start=True)
    assert host.plugin_status("recover-demo")["state"] == "fault"

    flag.write_text("ok", encoding="utf-8")
    host.restart_plugin("recover-demo")
    st = host.plugin_status("recover-demo")
    assert st["state"] == "running"
    assert st["error"] == ""

    # 写入用户配置/许可文件后卸载，keep_data=True 必须保留该目录
    lic_file = data_dir / "recover-demo" / "license.json"
    lic_file.parent.mkdir(parents=True, exist_ok=True)
    lic_file.write_text('{"license_id": "keep-me"}', encoding="utf-8")

    result = host.uninstall_plugin("recover-demo", keep_data=True)
    assert result["ok"] is True
    assert result["kept_data"] is True
    assert not (plugins_dir / "recover-demo").exists()
    assert host.plugin_status("recover-demo") is None
    assert lic_file.exists()


def test_updater_extract_enforces_actual_bytes_and_windows_file_uri(tmp_path, monkeypatch):
    # 1) 验证解压按真实解压字节数限流
    zpath = tmp_path / "big.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("payload.bin", b"\x00" * 2048)
    monkeypatch.setattr(updater, "_MAX_PLUGIN_ARCHIVE_BYTES", 512)
    with pytest.raises(updater.UpdateChannelError) as exc_info:
        updater._extract_plugin_package(zpath, "zip", tmp_path / "out")
    assert exc_info.value.code == "invalid_package"

    # 2) 验证 file:// URI 在 Windows 下正常解析下载
    pkg = tmp_path / "pkg.zip"
    raw = b"hello-plugin-zip"
    pkg.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    downloaded = updater.download_plugin_update(
        pkg.as_uri(), tmp_path / "dl", expected_sha256=sha
    )
    assert downloaded.read_bytes() == raw


# ------------------------------------------------------------------ Qt UI Tests


pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QDialog, QPushButton  # noqa: E402

from pet.plugin_card import PluginCard  # noqa: E402
from pet.plugin_settings_dialog import (  # noqa: E402
    PluginActivationDialog,
    PluginSettingsDialog,
)
from pet.plugin_update_panel import PluginUpdatesDialog  # noqa: E402
from pet.settings_plugins_domain import PluginsDomain  # noqa: E402


def _qapp():
    return QApplication.instance() or QApplication([])


def test_plugin_card_fault_shows_restart_button_and_feature_tooltips():
    app = _qapp()
    restarted: list[str] = []
    status = {
        "id": "demo-live",
        "name": "示例直播插件",
        "version": "1.0.0",
        "enabled": True,
        "state": "fault",
        "error": "连接超时",
        "signature_verified": True,
        "features": [
            {"id": "live", "name": "直播弹幕", "desc": "把直播间弹幕转发给桌宠", "enabled": True},
        ],
        "source": {"state": "error", "detail": "鉴权失败"},
    }
    card = PluginCard(status, on_restart=restarted.append)
    try:
        assert card.restart_button is not None
        assert card.restart_button.objectName() == "pluginRestartButton_demo-live"
        assert card.restart_button.isHidden() is False
        card.restart_button.click()
        app.processEvents()
        assert restarted == ["demo-live"]
        assert card.feature_toggles["live"].toolTip() == "把直播间弹幕转发给桌宠"
        assert card.source_status_label.property("pluginSourceStatus") is True
    finally:
        card.close()
        card.deleteLater()
        app.processEvents()


def test_plugins_domain_interactive_overwrite_and_restart(tmp_path, monkeypatch):
    app = _qapp()
    seed = b"\x44" * 32
    public_key = _ed_public_key(seed).hex()
    src_root = tmp_path / "src"
    pdir = _make_signed_plugin_dir(
        src_root, plugin_id="ov-demo", version="1.0.0",
        code=(
            "class _P:\n"
            "    def start(self, ctx):\n"
            "        pass\n"
            "    def stop(self):\n"
            "        pass\n"
            "def create_plugin():\n"
            "    return _P()\n"
        ),
        sign_seed=seed,
    )
    zip_path = _zip_plugin_dir(pdir, tmp_path / "ov-demo-1.0.0.zip")
    monkeypatch.setattr("pet.settings_plugins_domain.PLUGIN_TRUSTED_PUBLIC_KEY", public_key)

    host = PluginHost(
        plugins_dir=tmp_path / "installed",
        state_path=tmp_path / "plugins.json",
        data_dir=tmp_path / "data",
        public_key=public_key,
        core_version="0.1.0",
    )
    cfg = Config(tmp_path / "cfg")
    page = PluginsDomain(None, cfg, plugin_host=host)
    try:
        assert page.install_package(str(zip_path), interactive_overwrite=True) is True
        assert page.action_status_label.property("tone") == "ok"

        # 相同版本再次安装时走覆盖确认
        confirm_calls: list[str] = []
        monkeypatch.setattr(
            page, "_confirm_overwrite", lambda msg: (confirm_calls.append(msg), True)[1]
        )
        assert page.install_package(str(zip_path), interactive_overwrite=True) is True
        assert len(confirm_calls) == 1
        assert page.action_status_label.property("tone") == "ok"

        # 启用后点击重启恢复
        host.enable("ov-demo", start=True)
        page._restart_plugin("ov-demo")
        assert "已重启" in page.action_status_label.text()
        assert page.action_status_label.property("tone") == "ok"
    finally:
        host.stop_all()
        page.close()
        page.deleteLater()
        app.processEvents()


def test_plugin_settings_dialog_restart_and_uninstall_flow(monkeypatch):
    app = _qapp()

    class _Domain:
        id = "d"
        title = "基本"
        plugin_id = "p1"

        def __init__(self):
            self.applied = []

        def field_groups(self):
            return [{"id": "g", "title": "基本", "fields": (
                {"key": "room", "label": "房间", "type": "text", "default": "100"},
            )}]

        def values(self):
            return {"room": "100"}

        def apply(self, patch):
            self.applied.append(dict(patch))
            return {"ok": True}

    class _Host:
        def __init__(self):
            self.domain = _Domain()
            self.restarts = []
            self.uninstalls = []

        def settings_domains(self):
            return [self.domain]

        def plugin_status(self, pid):
            return {
                "id": pid,
                "name": "测试插件",
                "version": "1.0.0",
                "enabled": True,
                "state": "running",
                "signature_verified": True,
            }

        def plugin_runtime_status(self, pid):
            return {}

        def restart_plugin(self, pid):
            self.restarts.append(pid)

        def uninstall_plugin(self, pid, *, keep_data=True):
            self.uninstalls.append((pid, keep_data))
            return {"ok": True}

    host = _Host()
    dlg = PluginSettingsDialog(None, None, host, "p1")
    try:
        assert dlg.restart_button is not None and dlg.restart_button.isHidden() is False
        assert dlg.uninstall_button is not None and dlg.uninstall_button.isHidden() is False

        # 修改文本后直接点重启，应先落盘未提交的输入再重启
        row = dlg.rows["plugin/p1/0/room"]
        row.control.setText("888")
        dlg.restart_button.click()
        app.processEvents()
        assert host.domain.applied == [{"room": "888"}]
        assert host.restarts == ["p1"]
        assert dlg.message_label.text() == "插件已重启。"
        assert dlg.message_label.property("tone") == "ok"

        # 取消卸载确认不触发卸载
        monkeypatch.setattr(dlg, "_confirm_uninstall", lambda: False)
        dlg.uninstall_button.click()
        app.processEvents()
        assert host.uninstalls == []

        # 确认卸载：调用 uninstall_plugin(keep_data=True)，接受弹窗且不再向已删插件提交字段
        dlg.rows["plugin/p1/0/room"].control.setText("999")
        monkeypatch.setattr(dlg, "_confirm_uninstall", lambda: True)
        dlg.uninstall_button.click()
        app.processEvents()
        assert host.uninstalls == [("p1", True)]
        assert dlg.result() == QDialog.DialogCode.Accepted
        assert host.domain.applied == [{"room": "888"}]
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_activation_dialog_paste_and_multiline_trim():
    app = _qapp()
    submitted: list[str] = []
    dlg = PluginActivationDialog(
        None, "测试插件", {},
        lambda code: (submitted.append(code), {"ok": True, "message": "ok"})[1],
    )
    try:
        assert dlg.paste_button is not None
        assert dlg.paste_button.objectName() == "pluginActivationPaste"
        QApplication.clipboard().setText("  DSHL1.part1\n  part2  ")
        dlg.paste_button.click()
        app.processEvents()
        assert dlg.input.text() == "DSHL1.part1part2"
        dlg.confirm_button.click()
        app.processEvents()
        assert submitted == ["DSHL1.part1part2"]
        assert dlg.result() == QDialog.DialogCode.Accepted
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_updates_dialog_validates_http_and_flushes_on_check_and_close(tmp_path, monkeypatch):
    app = _qapp()
    cfg = Config(tmp_path / "cfg")
    seen_urls: list[str] = []

    class _Mgr:
        def cached_status(self, channel):
            return None

        def check(self, channel, *, force=False):
            seen_urls.append(cfg.get("plugin_update_index_url", ""))
            return updater.UpdateChannelStatus(
                channel="plugin", state="up_to_date", message="已是最新"
            )

    dlg = PluginUpdatesDialog(None, cfg, None, manager=_Mgr())
    try:
        assert dlg.findChild(QPushButton, "pluginUpdateIndexBrowse") is dlg.browse_index_button

        # 明文 http:// 应被拦截，不保存且不触发检查
        dlg.index_edit.setText("http://insecure.invalid/index.json")
        dlg.panel.check_plugin_updates()
        app.processEvents()
        assert cfg.get("plugin_update_index_url", "") == ""
        assert seen_urls == []
        assert dlg.index_status_label.property("tone") == "error"
        assert "https://" in dlg.index_status_label.text()

        # 粘贴合法 https:// 后不失焦直接点「立即检查更新」，应先保存再检查
        dlg.index_edit.setText("https://example.invalid/plugin-index.json")
        dlg.panel.check_plugin_updates()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not seen_urls:
            app.processEvents()
            time.sleep(0.01)
        assert seen_urls == ["https://example.invalid/plugin-index.json"]
        assert cfg.get("plugin_update_index_url") == "https://example.invalid/plugin-index.json"

        # 浏览本地索引文件应自动填充并保存
        local_idx = tmp_path / "local-index.json"
        local_idx.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(
            "pet.plugin_update_panel.QFileDialog.getOpenFileName",
            lambda *a, **kw: (str(local_idx), ""),
        )
        dlg.browse_index_button.click()
        app.processEvents()
        assert dlg.index_edit.text() == str(local_idx)
        assert cfg.get("plugin_update_index_url") == str(local_idx)

        # 修改后直接关窗应自动保存
        dlg.index_edit.setText("https://example.invalid/v2.json")
        dlg.done(0)
        app.processEvents()
        assert cfg.get("plugin_update_index_url") == "https://example.invalid/v2.json"
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_plugin_settings_dialog_visible_when_url_writeback_busy_and_metrics(tmp_path, monkeypatch):
    app = _qapp()

    class _LiveLikeDomain:
        id = "live"
        title = "直播弹幕"
        plugin_id = "dsh-pet-live"

        def __init__(self):
            self.data = {"platform": "off", "bili_room_id": "", "cli_path": ""}
            self.statuses = {"install_bit": "正在下载 50%", "login_bili": "未登录"}

        def field_groups(self):
            return [
                {"id": "platform", "title": "直播平台", "fields": (
                    {"key": "platform", "label": "平台", "type": "choice",
                     "choices": (("off", "未启用"), ("bili", "B站"), ("douyin", "抖音")),
                     "default": "off"},
                    {"key": "install_bit", "label": "bit 组件", "type": "action",
                     "button_text": "安装", "visible_when": {"platform": ("bili",)}},
                )},
                {"id": "room", "title": "直播间", "fields": (
                    {"key": "bili_room_id", "label": "B站房间号", "type": "text",
                     "default": "", "placeholder": "输入房间号或粘贴链接",
                     "visible_when": {"platform": ("bili",)}},
                    {"key": "cli_path", "label": "bit 路径", "type": "text",
                     "default": "", "path_kind": "file",
                     "visible_when": {"platform": ("bili",)}},
                )},
            ]

        def values(self):
            return dict(self.data)

        def action_status(self):
            return dict(self.statuses)

        def apply(self, patch):
            for k, v in patch.items():
                if k == "bili_room_id" and isinstance(v, str) and "live.bilibili.com/" in v:
                    v = v.rsplit("/", 1)[-1].split("?", 1)[0]
                self.data[k] = v
            return dict(self.data)

        def run_action(self, key, **_kw):
            return {"ok": True, "message": f"ran {key}"}

    class _Host:
        def __init__(self):
            self.domain = _LiveLikeDomain()

        def settings_domains(self):
            return [self.domain]

        def plugin_status(self, pid):
            return {
                "id": pid, "name": "DSH Pet Live", "version": "1.0.1",
                "enabled": True, "state": "running", "signature_verified": True,
            }

        def plugin_runtime_status(self, _pid):
            return {
                "source": {"state": "running", "platform": "bili", "room": "223344"},
                "metrics": {"counters": {
                    "received": 15, "proposals_submitted": 4, "dropped_total": 6,
                }},
            }

    host = _Host()
    dlg = PluginSettingsDialog(None, None, host, "dsh-pet-live")
    try:
        # 初始 platform=off：仅平台行可见，整个「直播间」分组自动隐藏
        room_row = dlg.rows["plugin/dsh-pet-live/0/bili_room_id"]
        path_row = dlg.rows["plugin/dsh-pet-live/0/cli_path"]
        assert room_row.isHidden() is True
        assert dlg._sections[1]["section"].isHidden() is True

        # 顶部摘要应展示本场弹幕统计
        assert dlg.metrics_summary_label.isHidden() is False
        assert "收到 15 条" in dlg.metrics_summary_label.text()
        assert "回复 4 次" in dlg.metrics_summary_label.text()

        # 切换到 B站：B站房间号、路径浏览与 bit 安装行立即出现
        plat_row = dlg.rows["plugin/dsh-pet-live/0/platform"]
        plat_row.control.setCurrentData("bili")
        app.processEvents()
        assert room_row.isHidden() is False
        assert path_row.isHidden() is False
        assert dlg._sections[1]["section"].isHidden() is False
        assert room_row.control.placeholderText() == "输入房间号或粘贴链接"

        # 正在下载状态应置灰防连点，完成后自动恢复可点
        install_btn = dlg.findChild(QPushButton, "pluginActionButton_dsh-pet-live_install_bit")
        assert install_btn is not None and install_btn.isEnabled() is False
        host.domain.statuses["install_bit"] = "bit 组件 安装完成"
        dlg._reload_action_statuses()
        assert install_btn.isEnabled() is True

        # 粘贴完整直播间链接自动回填提取后的纯数字房间号
        room_row.control.setText("https://live.bilibili.com/223344?from=x")
        room_row.control.editingFinished.emit()
        app.processEvents()
        assert room_row.control.text() == "223344"
        assert "223344" in dlg.message_label.text()
        assert dlg.message_label.property("tone") == "ok"

        # 路径字段带「浏览…」按钮并能直接落盘
        browse_btn = dlg.findChild(QPushButton, "pluginPathBrowse_dsh-pet-live_cli_path")
        assert browse_btn is not None
        fake_exe = tmp_path / "bit.exe"
        fake_exe.write_bytes(b"")
        monkeypatch.setattr(
            "pet.plugin_settings_dialog.QFileDialog.getOpenFileName",
            lambda *a, **kw: (str(fake_exe), ""),
        )
        browse_btn.click()
        app.processEvents()
        assert host.domain.data["cli_path"] == str(fake_exe)
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()
