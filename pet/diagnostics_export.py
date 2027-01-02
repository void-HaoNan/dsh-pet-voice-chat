# -*- coding: utf-8 -*-
"""一键导出脱敏诊断包（纯 stdlib，零联网，绝不导出任何凭据/密钥/Cookie）。

打包内容：
- ``environment.json``：主程序版本、Python/系统/Qt 版本、磁盘空间；
- ``config_sanitized.json``：脱敏后的主配置文件；
- ``plugins_status.json``：插件运行状态与诊断摘要（不含激活码或钥匙串）；
- ``plugin_settings/<id>.json``：脱敏后的插件配置文件（显式跳过 ``license.json``）；
- ``logs/<name>.log``：截断尾部并脱敏后的本机日志文件。
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
import time
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import __version__

DEFAULT_MAX_LOG_BYTES = 512 * 1024

_SENSITIVE_KEY_TOKENS = (
    "api_key",
    "apikey",
    "secret",
    "token",
    "cookie",
    "password",
    "passwd",
    "authorization",
    "credential",
    "private_key",
    "license_code",
    "access_key",
)

_SAFE_KEY_WHITELIST = frozenset({
    "signature_verified",
    "public_key",
    "keyring_ref",
    "legacy_keyring_refs",
})

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # OpenAI / Anthropic / Doubao 常见 Bearer / sk- 密钥
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), "sk-[REDACTED]"),
    # 离线激活码（DSHL1.<payload>.<sig>）
    (re.compile(r"\bDSHL1\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b"), "DSHL1.[REDACTED]"),
    # 常见直播/网页 Cookie 键值
    (
        re.compile(r"(?i)\b(SESSDATA|bili_jct|DedeUserID|sessionid|ttwid|passport_csrf_token)=([^;\s\"'&]+)"),
        r"\1=[REDACTED]",
    ),
    # 通用 key=value / "api_key": "..." 日志脱敏
    (
        re.compile(
            r"(?i)(\"?(?:api[_\-]?key|secret|access[_\-]?token|refresh[_\-]?token|token|cookie|password|authorization|private[_\-]?key)\"?\s*[:=]\s*\"?)([^\s,;\"'}\]]+)"
        ),
        r"\1[REDACTED]",
    ),
    # 屏蔽本机路径中的 Windows / POSIX 用户名
    (re.compile(r"([A-Za-z]:\\Users\\)([^\\/:*?\"<>|\r\n]+)"), r"\1<USER>"),
    (re.compile(r"([A-Za-z]:/Users/)([^/:*?\"<>|\r\n]+)"), r"\1<USER>"),
    (re.compile(r"(/Users/|/home/)([^/\s\"']+)"), r"\1<USER>"),
)


def redact_text(text: Any) -> str:
    """对日志/路径/错误文案执行多规则脱敏。"""
    result = str(text or "")
    if not result:
        return ""
    for pattern, repl in _REDACT_PATTERNS:
        result = pattern.sub(repl, result)
    return result


def _is_sensitive_key(key: str) -> bool:
    low = str(key or "").strip().lower()
    if not low or low in _SAFE_KEY_WHITELIST:
        return False
    if low.startswith("hotkey") or low.endswith("_hotkey"):
        return False
    return any(tok in low for tok in _SENSITIVE_KEY_TOKENS)


def sanitize_mapping(value: Any) -> Any:
    """递归脱敏任意 JSON 友好对象。"""
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                out[key_str] = "[REDACTED]" if v not in (None, "", [], {}) else v
            else:
                out[key_str] = sanitize_mapping(v)
        return out
    if isinstance(value, list):
        return [sanitize_mapping(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_mapping(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def _qt_version() -> str:
    try:
        import PySide6  # noqa: PLC0415

        return str(getattr(PySide6, "__version__", "") or "")
    except Exception:  # noqa: BLE001
        return ""


def _read_json_safe(path: Path) -> Any:
    try:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _read_tail_redacted(path: Path, max_bytes: int) -> str:
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
            raw = handle.read(max_bytes)
        prefix = f"[... truncated {size - max_bytes} bytes ...]\n" if size > max_bytes else ""
        return prefix + redact_text(raw.decode("utf-8", errors="replace"))
    except OSError as exc:
        return f"[unreadable log: {redact_text(exc)}]"


def collect_environment_info(config: Any = None) -> dict[str, Any]:
    """收集只读环境摘要（脱敏路径，不含任何私密凭据）。"""
    cfg_dir = str(getattr(config, "dir", "") or "").strip()
    disk_free_gb: float | None = None
    if cfg_dir:
        try:
            target = Path(cfg_dir)
            probe = target if target.exists() else target.parent
            if probe.exists():
                disk_free_gb = round(shutil.disk_usage(str(probe)).free / (1024 ** 3), 2)
        except OSError:
            disk_free_gb = None
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "app_version": str(__version__),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "pyside6_version": _qt_version(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "config_dir": redact_text(cfg_dir),
        "disk_free_gb": disk_free_gb,
    }


def _collect_log_files(config_dir: Path | None, local_dir: Path | None) -> list[Path]:
    seen: set[Path] = set()
    files: list[Path] = []
    for root in (config_dir, local_dir):
        if root is None or not root.is_dir():
            continue
        candidates = list(root.glob("*.log"))
        logs_sub = root / "logs"
        if logs_sub.is_dir():
            candidates.extend(logs_sub.glob("*.log"))
        for item in sorted(candidates, key=lambda p: p.name):
            try:
                resolved = item.resolve()
            except OSError:
                continue
            if resolved in seen or not item.is_file():
                continue
            seen.add(resolved)
            files.append(item)
    return files


def default_bundle_filename() -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return f"dsh-pet-diagnostics-{stamp}.zip"


def export_diagnostic_bundle(
    output_zip: str | os.PathLike[str],
    *,
    config: Any = None,
    plugin_host: Any = None,
    local_dir: str | os.PathLike[str] | None = None,
    max_log_bytes: int = DEFAULT_MAX_LOG_BYTES,
) -> dict[str, Any]:
    """生成脱敏诊断包 zip（原子落盘；绝不导出钥匙串或激活码）。"""
    target = Path(output_zip)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")

    cfg_dir_raw = str(getattr(config, "dir", "") or "").strip()
    cfg_dir = Path(cfg_dir_raw) if cfg_dir_raw else None
    resolved_local: Path | None = None
    if local_dir is not None:
        resolved_local = Path(local_dir)
    else:
        try:
            from .config import default_local_data_dir  # noqa: PLC0415

            resolved_local = Path(default_local_data_dir())
        except Exception:  # noqa: BLE001
            resolved_local = None

    written: list[str] = []
    try:
        with zipfile.ZipFile(part, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            def _write_json(arcname: str, obj: Any) -> None:
                payload = json.dumps(
                    sanitize_mapping(obj), ensure_ascii=False, indent=2
                )
                zf.writestr(arcname, payload.encode("utf-8"))
                written.append(arcname)

            _write_json("environment.json", collect_environment_info(config))

            # 脱敏配置快照
            cfg_snapshot: Any = None
            if cfg_dir is not None:
                cfg_snapshot = _read_json_safe(cfg_dir / "config.json")
            if cfg_snapshot is None and config is not None:
                raw_data = getattr(config, "_data", None)
                if isinstance(raw_data, Mapping):
                    cfg_snapshot = dict(raw_data)
            if cfg_snapshot is not None:
                _write_json("config_sanitized.json", cfg_snapshot)

            # 插件运行态与持久化状态（不导出激活码）
            plugins_payload: dict[str, Any] = {}
            if plugin_host is not None and callable(getattr(plugin_host, "status", None)):
                try:
                    plugins_payload["host_status"] = plugin_host.status()
                except Exception as exc:  # noqa: BLE001
                    plugins_payload["host_status_error"] = redact_text(exc)
            if cfg_dir is not None:
                disk_state = _read_json_safe(cfg_dir / "plugins.json")
                if disk_state is not None:
                    plugins_payload["plugins_json"] = disk_state
            if plugins_payload:
                _write_json("plugins_status.json", plugins_payload)

            # 插件独立设置（只读 settings.json，显式跳过 license.json 与任何密钥文件）
            if cfg_dir is not None:
                pdata = cfg_dir / "plugin-data"
                if pdata.is_dir():
                    for child in sorted(pdata.iterdir(), key=lambda p: p.name):
                        if not child.is_dir():
                            continue
                        settings_doc = _read_json_safe(child / "settings.json")
                        if settings_doc is not None:
                            _write_json(f"plugin_settings/{child.name}.json", settings_doc)

            # 脱敏日志尾部
            for log_file in _collect_log_files(cfg_dir, resolved_local):
                arcname = f"logs/{log_file.name}"
                if arcname in written:
                    arcname = f"logs/{log_file.parent.name}_{log_file.name}"
                content = _read_tail_redacted(log_file, max(1024, int(max_log_bytes)))
                zf.writestr(arcname, content.encode("utf-8"))
                written.append(arcname)

        os.replace(part, target)
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise

    return {
        "ok": True,
        "path": str(target),
        "files": written,
        "message": f"已导出脱敏诊断包（含 {len(written)} 项，已自动屏蔽密钥、Cookie 与用户名）",
    }


__all__ = [
    "collect_environment_info",
    "default_bundle_filename",
    "export_diagnostic_bundle",
    "redact_text",
    "sanitize_mapping",
]
