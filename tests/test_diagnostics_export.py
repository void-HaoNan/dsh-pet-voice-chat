# -*- coding: utf-8 -*-
"""脱敏诊断包导出与隐私边界回归测试。"""
from __future__ import annotations

import json
import os
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from pet.config import Config
from pet.diagnostics_export import (
    export_diagnostic_bundle,
    redact_text,
    sanitize_mapping,
)


def test_redact_text_strips_keys_cookies_license_codes_and_usernames():
    raw = (
        "Authorization: Bearer abcdef1234567890xyz\n"
        "key=sk-1234567890abcdef123456\n"
        "SESSDATA=secret_cookie_val; bili_jct=csrf_secret_99\n"
        "code=DSHL1.eyJsaWNlbnNlIjoidGVzdCJ9.deadbeef12345678\n"
        r"path=C:\Users\AliceRealName\AppData\Roaming\dsh-pet-voice-chat\config.json"
    )
    cleaned = redact_text(raw)
    for leaked in (
        "abcdef1234567890xyz",
        "sk-1234567890abcdef123456",
        "secret_cookie_val",
        "csrf_secret_99",
        "eyJsaWNlbnNlIjoidGVzdCJ9",
        "AliceRealName",
    ):
        assert leaked not in cleaned
    assert "[REDACTED]" in cleaned
    assert r"C:\Users\<USER>\AppData" in cleaned


def test_sanitize_mapping_preserves_safe_fields_and_redacts_secrets():
    doc = {
        "api_key": "sk-super-secret-value-1234",
        "doubao_token": "tok-99999999",
        "hotkey_toggle_chat": "Ctrl+Shift+C",
        "signature_verified": True,
        "public_key": "pubhex123",
        "nested": {"cookie": "SESSDATA=abc123", "room_id": "223344"},
    }
    sanitized = sanitize_mapping(doc)
    assert sanitized["api_key"] == "[REDACTED]"
    assert sanitized["doubao_token"] == "[REDACTED]"
    assert sanitized["hotkey_toggle_chat"] == "Ctrl+Shift+C"
    assert sanitized["signature_verified"] is True
    assert sanitized["public_key"] == "pubhex123"
    assert sanitized["nested"]["cookie"] == "[REDACTED]"
    assert sanitized["nested"]["room_id"] == "223344"


def test_export_diagnostic_bundle_creates_redacted_zip_and_skips_license_file(tmp_path):
    cfg_dir = tmp_path / "appdata"
    local_dir = tmp_path / "local"
    cfg_dir.mkdir()
    local_dir.mkdir()

    cfg = Config(cfg_dir)
    cfg.set("pet_name", "测试桌宠")
    cfg.save()
    actual_dir = cfg_dir if (cfg_dir / "config.json").is_file() else cfg_dir / "dsh-pet-voice-chat"
    if getattr(cfg, "dir", None):
        from pathlib import Path

        actual_dir = Path(cfg.dir)
    # 模拟异常脏配置里有明文密钥，导出必须彻底脱敏
    cfg_json = actual_dir / "config.json"
    raw_cfg = json.loads(cfg_json.read_text(encoding="utf-8"))
    raw_cfg["api_key"] = "sk-should-never-leak-999999"
    cfg_json.write_text(json.dumps(raw_cfg, ensure_ascii=False), encoding="utf-8")

    (actual_dir / "plugins.json").write_text(
        json.dumps({"schema": 1, "plugins": {"dsh-pet-live": {"enabled": True}}}),
        encoding="utf-8",
    )
    pdata = actual_dir / "plugin-data" / "dsh-pet-live"
    pdata.mkdir(parents=True)
    (pdata / "settings.json").write_text(
        json.dumps({"platform": "bili", "bili_room_id": "223344", "cookie": "SESSDATA=topsecret"}),
        encoding="utf-8",
    )
    # license.json 绝不允许进入诊断包
    (pdata / "license.json").write_text(
        json.dumps({"code": "DSHL1.secretpayload.secretsig"}), encoding="utf-8"
    )
    (local_dir / "voice-tts-server.log").write_text(
        "2027-01-01 INFO Bearer supersecretbearertoken123\n"
        r"2027-01-01 INFO dir=C:\Users\RealOwner\models" + "\n",
        encoding="utf-8",
    )

    class _FakeHost:
        def status(self):
            return {"plugins": [{"id": "dsh-pet-live", "state": "running", "signature_verified": True}]}

    out_zip = tmp_path / "out" / "diag.zip"
    result = export_diagnostic_bundle(
        out_zip, config=cfg, plugin_host=_FakeHost(), local_dir=local_dir
    )
    assert result["ok"] is True
    assert out_zip.is_file()

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert "environment.json" in names
        assert "config_sanitized.json" in names
        assert "plugins_status.json" in names
        assert "plugin_settings/dsh-pet-live.json" in names
        assert "logs/voice-tts-server.log" in names
        assert not any("license.json" in n for n in names)

        all_text = "\n".join(zf.read(n).decode("utf-8") for n in names)
        for secret in (
            "sk-should-never-leak-999999",
            "topsecret",
            "secretpayload",
            "supersecretbearertoken123",
            "RealOwner",
        ):
            assert secret not in all_text


def test_environment_panel_export_diagnostics_button(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from pet.settings_environment import EnvironmentCheckPanel

    app = QApplication.instance() or QApplication([])
    cfg = Config(tmp_path / "appdata")
    cfg.save()
    panel = EnvironmentCheckPanel(cfg)
    try:
        assert panel.export_diagnostics_button.objectName() == "environmentExportDiagnostics"
        assert panel.export_diagnostics_button.autoDefault() is False
        out_zip = tmp_path / "diag.zip"
        assert panel.export_diagnostics(str(out_zip)) is True
        assert out_zip.is_file()
        assert panel.export_status_label.isHidden() is False
        assert "已导出脱敏诊断包" in panel.export_status_label.text()
    finally:
        panel.close()
        panel.deleteLater()
        app.processEvents()
