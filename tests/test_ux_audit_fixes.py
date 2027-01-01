# -*- coding: utf-8 -*-
"""UX 全面审计修复回归测试（覆盖设置交互、搜索、模型列表、气泡翻页、截屏与记忆）。"""
from __future__ import annotations

import io
import json
import os
import urllib.error

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import pet.modern_settings_dialog as settings_mod  # noqa: E402
from pet.config import Config  # noqa: E402
from pet.settings_widgets import (  # noqa: E402
    BrowserDoubleSpinBox,
    BrowserSpinBox,
    ModernSelect,
)


def _app():
    return QApplication.instance() or QApplication([])


def test_unfocused_browser_spinboxes_ignore_wheel_events():
    _app()
    spin = BrowserSpinBox()
    spin.setRange(0, 100)
    spin.setValue(50)
    dspin = BrowserDoubleSpinBox()
    dspin.setRange(0.0, 10.0)
    dspin.setValue(1.5)

    for widget, expected in ((spin, 50), (dspin, 1.5)):
        assert widget.focusPolicy() == Qt.FocusPolicy.StrongFocus
        ev = QWheelEvent(
            QPointF(10, 10),
            QPointF(10, 10),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        widget.wheelEvent(ev)
        assert ev.isAccepted() is False
        assert widget.value() == expected


def test_quiet_minutes_select_is_modern_select_and_feature_cards_are_searchable(
    tmp_path, monkeypatch
):
    _app()
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    cfg = Config(tmp_path)
    cfg.set("feature_activation", [])  # 核心模式：所有可选功能未激活
    dialog = settings_mod.ModernSettingsDialog(cfg, include_ai=True)
    try:
        assert isinstance(dialog.quiet_minutes_select, ModernSelect)
        # 未激活的可选模块（如「天气」）应能被设置搜索命中「功能」页卡片
        dialog.search_edit.setText("天气")
        assert dialog._search_matches, "核心模式下搜「天气」应命中功能卡片"
    finally:
        dialog.close()
        _app().processEvents()


def test_collision_sound_volume_hidden_prerequisite_points_to_sound_toggle(
    tmp_path, monkeypatch
):
    _app()
    from pet import settings_search

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    cfg = Config(tmp_path)
    cfg.set("collision_enabled", True)
    cfg.set("collision_sound_enabled", False)
    dialog = settings_mod.ModernSettingsDialog(cfg, include_ai=False)
    try:
        vol_row = dialog.findChild(
            settings_mod.SettingRow, "settingRow_collision_sound_volume"
        )
        assert vol_row is not None
        prereq = settings_search.find_hidden_prerequisite_row(dialog, vol_row)
        assert prereq is not None
        assert prereq.objectName() == "settingRow_collision_sound_enabled"
    finally:
        dialog.close()
        _app().processEvents()


def test_voice_component_required_disk_mb_is_in_mb_not_bytes(tmp_path):
    from pet import voice_components as vc

    cfg = Config(tmp_path)
    comp = vc.gpt_sovits_component(cfg)
    # 18000 MB 解压 + ~10 GB 压缩包 ≈ 28000 MB，绝不能把 10^10 字节直接加进 MB
    assert 18000 <= comp.required_disk_mb < 100000


def test_voice_component_status_allows_narrow_width_without_overflow(tmp_path):
    _app()
    from pet.voice_component_ui import VoiceComponentStatus

    cfg = Config(tmp_path)
    widget = VoiceComponentStatus(cfg, kind="asr", component_id="asr-whisper")
    try:
        assert widget.minimumSizeHint().width() == 0
    finally:
        widget.cleanup()
        widget.deleteLater()


def test_fetch_model_list_falls_back_to_chat_path_v1_models_on_404(monkeypatch):
    from pet.chat import providers
    from pet.chat.models import ProviderConfig

    seen_urls: list[str] = []

    class _Resp:
        status = 200

        def read(self, *_a):
            return json.dumps({"data": [{"id": "gpt-4o"}]}).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def _fake_urlopen(req, timeout=None, context=None):
        url = req.full_url
        seen_urls.append(url)
        if url == "https://api.openai.com/models":
            raise urllib.error.HTTPError(
                url, 404, "Not Found", {}, io.BytesIO(b"{}")
            )
        return _Resp()

    monkeypatch.setattr(providers, "_urlopen", _fake_urlopen)
    cfg = ProviderConfig(
        "openai-compat",
        name="OpenAI",
        base_url="https://api.openai.com",
        chat_path="/v1/chat/completions",
        api_key="sk-test",
    )
    res = providers.fetch_model_list(cfg)
    assert res.ok is True
    assert res.models == ["gpt-4o"]
    assert seen_urls == [
        "https://api.openai.com/models",
        "https://api.openai.com/v1/models",
    ]


def test_speech_bubble_interactive_multipage_flips_even_when_chat_interactive():
    _app()
    from pet.speech_bubble import PetSpeechBubble

    bubble = PetSpeechBubble()
    try:
        bubble.set_interactive(True)
        bubble._interactive_active = True
        bubble._pages = ["第一页", "第二页"]
        bubble._page_index = 0
        clicks = []
        bubble.clicked.connect(lambda: clicks.append(True))

        ev = QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease,
            QPointF(10, 10),
            QPointF(10, 10),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        bubble.mouseReleaseEvent(ev)
        assert bubble._page_index == 1
        assert clicks == [], "交互多页气泡翻页时不得误触发普通聊天点击"
    finally:
        bubble.close()
        bubble.deleteLater()


def test_screen_ask_dialog_escape_clears_or_closes_with_input_focus(tmp_path):
    _app()
    from pet.screen_capture.ask_dialog import ScreenAskDialog

    dlg = ScreenAskDialog(Config(tmp_path))
    try:
        dlg.show()
        dlg._input.setFocus()
        dlg._input.setText("这是什么")
        _app().processEvents()

        esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        dlg.keyPressEvent(esc)
        assert dlg._input.text() == ""
        assert dlg.isVisible() is True

        esc2 = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        dlg.keyPressEvent(esc2)
        assert dlg.isVisible() is False
    finally:
        dlg.close()
        dlg.deleteLater()


def test_memory_service_remember_danmaku_works_without_explicit_now(tmp_path):
    from pet.memory.service import MemoryService

    svc = MemoryService(tmp_path / "memory.db", character_id="feiyu")
    try:
        entry = svc.remember_danmaku(
            events=[{"text": "主播今天玩什么游戏", "who": "观众A", "kind": "danmaku"}],
            session_id="bili:1001",
        )
        assert entry is not None
    finally:
        svc.close()


def test_desktop_notification_variable_height_stack_does_not_overlap_and_emits_closed():
    _app()
    from pet.desktop_notify import DesktopNotification, position_stack

    tall = DesktopNotification("语音启动中", "第一行\n第二行\n第三行\n第四行", progress="加载中")
    short = DesktopNotification("提醒", "单行消息")
    closed_events: list[bool] = []
    tall.closed.connect(lambda: closed_events.append(True))
    try:
        tall.show()
        short.show()
        position_stack([tall, short])
        # 上方通知底边必须严格高于下方通知顶边（绝不重叠）
        assert short.geometry().bottom() < tall.geometry().top()
        tall.close()
        assert closed_events == [True]
    finally:
        tall.close()
        short.close()
        tall.deleteLater()
        short.deleteLater()


def test_festival_clean_birthday_accepts_year_month_day():
    from pet.festival.service import clean_birthday

    assert clean_birthday("1998-10-24") == "10-24"
    assert clean_birthday("2001/5/6") == "05-06"
    assert clean_birthday("1999年03月09日") == "03-09"
    assert clean_birthday("02-30") == ""


def test_chat_reply_voice_clean_for_speech_strips_bare_urls_and_emojis():
    from pet.chat_reply_voice import clean_for_speech

    cleaned = clean_for_speech("参考来源：https://example.com/a/b?x=1 🎉 完成！")
    assert "https://" not in cleaned
    assert "🎉" not in cleaned
    assert "参考来源" in cleaned and "完成" in cleaned


def test_web_search_fetch_page_text_blocks_ssrf_loopback_and_private_ips():
    from pet.chat.web_search import WebSearchError, fetch_page_text

    for bad_url in (
        "http://127.0.0.1:9880/control?command=exit",
        "http://localhost:8001/health",
        "http://192.168.1.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:9880/set_gpt_weights",
    ):
        with pytest.raises(WebSearchError, match="本机或内网"):
            fetch_page_text(bad_url)


def test_doubao_tts_rejects_non_ascii_key_and_maps_http_401(monkeypatch):
    import urllib.request

    from dsh_pet_voice_chat.tts import DoubaoCloudTts, TtsUnavailable

    bad = DoubaoCloudTts("sk-中文-key")
    with pytest.raises(TtsUnavailable, match="非法字符"):
        bad.open_stream("你好")

    def _raise_401(req, timeout=None):
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _raise_401)
    good = DoubaoCloudTts("sk-valid-ascii")
    with pytest.raises(TtsUnavailable, match="无效或无语音合成权限"):
        good.open_stream("你好")


def test_local_asr_status_banner_reads_live_unsaved_values(tmp_path):
    _app()
    from pet.asr_status_banner import LocalAsrStatusBanner

    cfg = Config(tmp_path)
    cfg.set("voice_chat_asr_backend", "whisper")
    live = {"voice_chat_asr_backend": "qwen3", "voice_chat_asr_url": "http://127.0.0.1:8002"}
    banner = LocalAsrStatusBanner(cfg, value_reader=lambda key: live.get(key))
    try:
        assert banner._backend() == "qwen3"
        assert banner._manager_kwargs()["url"] == "http://127.0.0.1:8002"
    finally:
        banner.deleteLater()


def test_open_chat_hotkey_gated_by_chat_feature(monkeypatch):
    from pet import feature_activation, settings_hotkeys

    monkeypatch.setattr(
        feature_activation, "is_active", lambda fid: fid != "chat"
    )
    assert settings_hotkeys.action_is_active("open_chat") is False
    monkeypatch.setattr(
        feature_activation, "is_active", lambda fid: fid == "chat"
    )
    assert settings_hotkeys.action_is_active("open_chat") is True


def test_memory_store_checkpoint_runs_even_without_fts5(tmp_path):
    from pet.memory.store import MemoryStore

    store = MemoryStore(tmp_path / "memory.db", enable_fts=False)
    try:
        assert store.fts_enabled is False
        res = store.checkpoint("PASSIVE")
        assert res is not None
    finally:
        store.close(checkpoint=True)

