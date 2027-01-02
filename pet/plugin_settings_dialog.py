# -*- coding: utf-8 -*-
"""插件设置弹窗：许可与激活、声明式设置字段（即时保存）与动作按钮。"""
from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Mapping
from typing import Any

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .plugin_card import (
    format_duration,
    format_remaining,
    license_view,
    load_plugin_icon,
    normalize_field_groups,
    plugin_state_badge,
    plugin_state_tooltip,
    row_key,
    source_status_view,
)
from .settings_widgets import (
    BrowserSpinBox,
    ModernSelect,
    SettingRow,
    SettingsSection,
    ToggleSwitch,
)

log = logging.getLogger(__name__)

__all__ = [
    "PluginActivationDialog",
    "PluginSettingsDialog",
    "UNSUPPORTED_ACTION_MESSAGE",
    "call_run_action",
]

UNSUPPORTED_ACTION_MESSAGE = "当前插件版本不支持该操作，请更新插件"


def _friendly_error(exc: BaseException) -> str:
    """把异常转成不含异常类名的可读中文提示。"""
    detail = str(exc or "").strip()
    return f"操作失败：{detail}" if detail else "操作失败，请重试"


def _invoke_runner(runner, key: str, parent, value, with_value: bool):
    try:
        signature = inspect.signature(runner)
    except (TypeError, ValueError):
        if with_value:
            return runner(key, parent=parent, value=value)
        return runner(key, parent=parent)
    parameters = signature.parameters
    accepts_kwargs = any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    keyword_kinds = (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    )
    kwargs: dict[str, Any] = {}
    parent_param = parameters.get("parent")
    if accepts_kwargs or (parent_param is not None and parent_param.kind in keyword_kinds):
        kwargs["parent"] = parent
    if with_value:
        value_param = parameters.get("value")
        if accepts_kwargs or (value_param is not None and value_param.kind in keyword_kinds):
            kwargs["value"] = value
    return runner(key, **kwargs)


def call_run_action(domain, key: str, *, parent=None, value=None,
                    with_value: bool = False) -> dict[str, Any]:
    """调用插件设置域的 run_action，统一返回 {ok, message} 并兼容旧签名。"""
    runner = getattr(domain, "run_action", None)
    if not callable(runner):
        return {"ok": False, "message": UNSUPPORTED_ACTION_MESSAGE}
    try:
        result = _invoke_runner(runner, key, parent, value, with_value)
    except Exception as exc:  # noqa: BLE001 - 动作异常转可读文案
        log.exception("执行插件动作失败：%s", key)
        return {"ok": False, "message": _friendly_error(exc)}
    if result is None:
        return {"ok": True, "message": ""}
    if isinstance(result, Mapping):
        payload = dict(result)
        raw_ok = payload.get("ok", True)
        if isinstance(raw_ok, str):
            payload["ok"] = raw_ok.strip().lower() not in ("", "0", "false", "no")
        else:
            payload["ok"] = bool(raw_ok)
        payload["message"] = str(payload.get("message") or "")
        if not payload["ok"] and payload["message"].startswith("未知操作"):
            payload["message"] = UNSUPPORTED_ACTION_MESSAGE
        if not payload["ok"] and not payload["message"]:
            payload["message"] = "操作失败。"
        return payload
    return {"ok": True, "message": str(result)}


class PluginSettingsDialog(QDialog):
    """单个插件的设置弹窗：头部概览 + 许可与激活 + 声明式字段（即时保存）。"""

    def __init__(self, dialog, config, plugin_host, plugin_id: str, *,
                 standalone: bool = False, parent=None):
        owner = parent if parent is not None else dialog
        super().__init__(owner)
        self.dialog = dialog
        self.config = config
        self.plugin_host = plugin_host
        self.plugin_id = str(plugin_id or "").strip()
        self.standalone = bool(standalone)
        self._apply_theme(owner)
        self.domains = self._collect_domains()
        self.status = self._read_status()
        self.runtime = self._read_runtime()
        self.license = license_view(self._manifest_license(), self.runtime)
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._on_tick)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1500)
        self._poll_timer.timeout.connect(self._poll_status)
        self._license_t0 = time.monotonic()
        self._last_activation_result: dict[str, Any] = {"ok": False, "message": ""}
        self.runtime_summary = None
        self.source_summary_label = None
        self.metrics_summary_label = None
        self.diagnostic_summary_label = None
        self._last_diagnostic_key = ""
        self.title_label = None
        self.signature_badge = None
        self.state_badge = None
        self.header_activate_button = None
        self.restart_button = None
        self.close_button = None
        self.uninstall_button = None
        self._uninstalled = False
        self.license_card = None
        self.license_badge = None
        self.license_detail = None
        self.trial_button = None
        self.activate_button = None
        self.message_label = None
        self.scroll = None
        self.body = None
        self.rows: dict[str, SettingRow] = {}
        self._field_entries: list[dict[str, Any]] = []
        self._sections: list[dict[str, Any]] = []
        self._build_ui()
        self._populate_license_card()
        self._build_fields()
        self._refresh_runtime_summary()

    def _apply_theme(self, owner) -> None:
        self.setObjectName("pluginSettingsDialog")
        self.setProperty("modernStyle", True)
        self.setModal(True)
        if owner is not None:
            style = owner.styleSheet()
            if style:
                self.setStyleSheet(style)
            self.setProperty("settingsDark", owner.property("settingsDark"))

    # ------------------------------------------------------------ 数据读取

    def _plugin_name(self) -> str:
        return str(self.status.get("name") or self.plugin_id or "插件").strip()

    def _collect_domains(self) -> list:
        getter = getattr(self.plugin_host, "settings_domains", None)
        if not callable(getter):
            return []
        try:
            domains = list(getter() or [])
        except Exception:  # noqa: BLE001
            log.debug("读取插件设置域失败", exc_info=True)
            return []
        return [
            domain for domain in domains
            if str(getattr(domain, "plugin_id", "") or "") == self.plugin_id
        ]

    def _read_status(self) -> dict[str, Any]:
        host = self.plugin_host
        doc = None
        try:
            getter = getattr(host, "plugin_status", None)
            if callable(getter):
                doc = getter(self.plugin_id)
            elif callable(getattr(host, "status", None)):
                payload = host.status() or {}
                items = payload.get("plugins") if isinstance(payload, Mapping) else None
                for item in items or []:
                    if isinstance(item, Mapping) and str(item.get("id") or "") == self.plugin_id:
                        doc = item
                        break
        except Exception:  # noqa: BLE001
            log.debug("读取插件状态失败", exc_info=True)
            doc = None
        return dict(doc) if isinstance(doc, Mapping) else {}

    def _read_runtime(self):
        getter = getattr(self.plugin_host, "plugin_runtime_status", None)
        if not callable(getter):
            return None
        try:
            data = getter(self.plugin_id)
        except Exception:  # noqa: BLE001
            log.debug("读取插件运行状态失败", exc_info=True)
            return None
        return data if isinstance(data, Mapping) else None

    def _manifest_license(self):
        value = self.status.get("license")
        return value if isinstance(value, Mapping) else None

    def _action_domain(self):
        for domain in self.domains:
            if callable(getattr(domain, "run_action", None)):
                return domain
        return None

    def _read_domain_values(self, domain) -> dict[str, Any]:
        getter = getattr(domain, "values", None)
        if not callable(getter):
            return {}
        try:
            values = getter()
        except Exception as exc:  # noqa: BLE001
            log.exception("读取插件设置值失败：%s", getattr(domain, "id", ""))
            self._show_message(f"读取插件设置失败：{exc}", tone="error")
            return {}
        return dict(values) if isinstance(values, Mapping) else {}

    def _read_action_status(self, domain) -> dict[str, str]:
        getter = getattr(domain, "action_status", None)
        if not callable(getter):
            return {}
        try:
            raw = getter()
        except Exception:  # noqa: BLE001
            log.debug("读取插件动作状态失败", exc_info=True)
            return {}
        if not isinstance(raw, Mapping):
            return {}
        return {str(key): str(value) for key, value in raw.items() if value is not None}

    # ------------------------------------------------------------ 构建

    def _badge_label(self, text: str, tone: str, object_name: str,
                     parent: QWidget, tooltip: str = "") -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName(object_name)
        label.setProperty("badge", True)
        label.setProperty("tone", tone)
        if tooltip:
            label.setToolTip(tooltip)
        return label

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    def _build_ui(self) -> None:
        name = self._plugin_name()
        self.setWindowTitle(f"插件设置 · {name}")
        self.resize(680, 600)
        self.setMinimumWidth(600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        icon = QLabel(self)
        icon.setObjectName("pluginSettingsIcon")
        icon.setFixedSize(48, 48)
        icon.setPixmap(load_plugin_icon(
            self.status.get("plugin_dir"), self.status.get("icon"), name, self.plugin_id))
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)

        head_text = QVBoxLayout()
        head_text.setContentsMargins(0, 0, 0, 0)
        head_text.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.title_label = QLabel(name, self)
        self.title_label.setObjectName("pluginSettingsTitle")
        title_row.addWidget(self.title_label)
        version = str(self.status.get("version") or "").strip()
        if version:
            version_label = QLabel(f"v{version}", self)
            version_label.setObjectName("pluginVersion")
            title_row.addWidget(version_label)
        signed = bool(self.status.get("signature_verified"))
        self.signature_badge = self._badge_label(
            "已验签" if signed else "未验签", "ok" if signed else "warn",
            "pluginSettingsSignatureBadge", self,
            "插件包已通过 Ed25519 签名与内容完整性校验" if signed else "插件包未通过签名校验")
        title_row.addWidget(self.signature_badge)
        state_text, state_tone = plugin_state_badge(self.status)
        self.state_badge = self._badge_label(
            state_text, state_tone, "pluginSettingsStateBadge", self,
            plugin_state_tooltip(self.status))
        title_row.addWidget(self.state_badge)
        title_row.addStretch(1)
        head_text.addLayout(title_row)
        header.addLayout(head_text, 1)

        self.header_activate_button = QPushButton("输入激活码…", self)
        self.header_activate_button.setObjectName("pluginSettingsActivateButton")
        self.header_activate_button.setAutoDefault(False)
        self.header_activate_button.setDefault(False)
        self.header_activate_button.setToolTip("输入离线激活码以立即激活永久买断授权")
        self.header_activate_button.clicked.connect(
            lambda _checked=False: self._open_activation())
        header.addWidget(self.header_activate_button, 0, Qt.AlignmentFlag.AlignTop)
        self._sync_header_activate_button()

        self.restart_button = QPushButton("重启插件", self)
        self.restart_button.setObjectName("pluginSettingsRestartButton")
        self.restart_button.setAutoDefault(False)
        self.restart_button.setDefault(False)
        self.restart_button.setToolTip("重新加载插件运行态（已保存的设置会保留）")
        self.restart_button.clicked.connect(lambda _checked=False: self._restart_plugin())
        header.addWidget(self.restart_button, 0, Qt.AlignmentFlag.AlignTop)
        self._sync_header_activate_button()
        self._sync_restart_button()

        self.close_button = QPushButton("关闭", self)
        self.close_button.setObjectName("pluginSettingsClose")
        self.close_button.setAutoDefault(False)
        self.close_button.setDefault(False)
        self.close_button.clicked.connect(lambda _checked=False: self.reject())
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        self.runtime_summary = QFrame(self)
        self.runtime_summary.setObjectName("pluginRuntimeSummary")
        summary_layout = QVBoxLayout(self.runtime_summary)
        summary_layout.setContentsMargins(12, 8, 12, 8)
        summary_layout.setSpacing(4)
        self.source_summary_label = QLabel("", self.runtime_summary)
        self.source_summary_label.setObjectName("pluginSourceStatusSummary")
        self.source_summary_label.setWordWrap(True)
        self.metrics_summary_label = QLabel("", self.runtime_summary)
        self.metrics_summary_label.setObjectName("pluginLiveMetricsSummary")
        self.metrics_summary_label.setProperty("hintStyle", True)
        self.metrics_summary_label.setWordWrap(True)
        self.metrics_summary_label.hide()
        self.diagnostic_summary_label = QLabel("", self.runtime_summary)
        self.diagnostic_summary_label.setObjectName("pluginLatestDiagnostic")
        self.diagnostic_summary_label.setProperty("hintStyle", True)
        self.diagnostic_summary_label.setWordWrap(True)
        summary_layout.addWidget(self.source_summary_label)
        summary_layout.addWidget(self.metrics_summary_label)
        summary_layout.addWidget(self.diagnostic_summary_label)
        self.runtime_summary.hide()
        layout.addWidget(self.runtime_summary)

        self.license_card = QFrame(self)
        self.license_card.setObjectName("pluginLicenseCard")
        self._license_layout = QVBoxLayout(self.license_card)
        self._license_layout.setContentsMargins(14, 12, 14, 12)
        self._license_layout.setSpacing(8)
        layout.addWidget(self.license_card)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("pluginSettingsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget(self.scroll)
        self.body.setObjectName("pluginSettingsBody")
        self._body_layout = QVBoxLayout(self.body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(16)
        self.scroll.setWidget(self.body)
        layout.addWidget(self.scroll, 1)

        self.message_label = QLabel("", self)
        self.message_label.setObjectName("pluginSettingsMessage")
        self.message_label.setWordWrap(True)
        self.message_label.hide()
        layout.addWidget(self.message_label)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        hint = QLabel("所有修改即时保存", self)
        hint.setObjectName("settingHint")
        footer.addWidget(hint)
        footer.addStretch(1)
        self.uninstall_button = QPushButton("卸载插件…", self)
        self.uninstall_button.setObjectName("pluginUninstallButton")
        self.uninstall_button.setAutoDefault(False)
        self.uninstall_button.setDefault(False)
        self.uninstall_button.setToolTip("停用并删除插件程序文件（会保留插件设置与许可数据）")
        self.uninstall_button.clicked.connect(lambda _checked=False: self._uninstall_plugin())
        self.uninstall_button.setVisible(
            callable(getattr(self.plugin_host, "uninstall_plugin", None)))
        footer.addWidget(self.uninstall_button)
        layout.addLayout(footer)

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _populate_license_card(self) -> None:
        self._license_t0 = time.monotonic()
        self._clear_layout(self._license_layout)
        self.license_badge = None
        self.license_detail = None
        self.trial_button = None
        self.activate_button = None
        if self.license is None:
            self.license_card.hide()
            return
        self.license_card.show()

        header_widget = QWidget(self.license_card)
        header_row = QHBoxLayout(header_widget)
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)
        title = QLabel("许可与激活", header_widget)
        title.setObjectName("sectionTitle")
        header_row.addWidget(title)
        self.license_badge = self._badge_label(
            self.license["badge"], self.license["tone"],
            "pluginLicenseStatusBadge", header_widget)
        header_row.addWidget(self.license_badge)
        header_row.addStretch(1)
        self._license_layout.addWidget(header_widget)

        self.license_detail = QLabel(self.license["detail"], self.license_card)
        self.license_detail.setObjectName("pluginLicenseDetail")
        self.license_detail.setWordWrap(True)
        self._license_layout.addWidget(self.license_detail)

        action_domain = self._action_domain()
        show_trial = bool(
            action_domain is not None and self.license.get("can_start_trial"))
        if show_trial:
            buttons_widget = QWidget(self.license_card)
            buttons = QHBoxLayout(buttons_widget)
            buttons.setContentsMargins(0, 0, 0, 0)
            buttons.setSpacing(8)
            self.trial_button = QPushButton(
                f"开始 {format_duration(self.license['trial_seconds'])}试用", buttons_widget)
            self.trial_button.setObjectName("pluginTrialButton")
            self.trial_button.setAutoDefault(False)
            self.trial_button.setDefault(False)
            self.trial_button.clicked.connect(lambda _checked=False: self._start_trial())
            buttons.addWidget(self.trial_button)
            buttons.addStretch(1)
            self._license_layout.addWidget(buttons_widget)
        self._sync_header_activate_button()
        self._sync_timer()

    def _build_fields(self) -> None:
        rendered_any = False
        for domain_index, domain in enumerate(self.domains):
            groups_getter = getattr(domain, "field_groups", None)
            builder = getattr(domain, "build_page", None)
            if callable(groups_getter):
                try:
                    raw_groups = groups_getter()
                except Exception as exc:  # noqa: BLE001
                    log.exception("读取插件设置分组失败：%s", getattr(domain, "id", ""))
                    self._add_body_hint(f"读取插件设置失败：{exc}")
                    rendered_any = True
                    continue
                groups = normalize_field_groups(raw_groups)
                if not groups:
                    continue
                values = self._read_domain_values(domain)
                statuses = self._read_action_status(domain)
                domain_title = str(
                    getattr(domain, "title", "") or getattr(domain, "id", "") or "设置").strip()
                for group in groups:
                    rows = [
                        self._build_field_row(domain_index, domain, field, values, statuses)
                        for field in group["fields"]
                    ]
                    section = SettingsSection(
                        group["title"] or domain_title, rows, self.body)
                    self._body_layout.addWidget(section)
                    self._sections.append({"section": section, "rows": rows})
                rendered_any = True
            elif callable(builder):
                rendered_any = True
                holder = QWidget(self.body)
                holder_layout = QVBoxLayout(holder)
                holder_layout.setContentsMargins(0, 0, 0, 0)
                holder_layout.setSpacing(4)
                self._body_layout.addWidget(holder)
                self._build_custom_page(domain, holder)
        if not rendered_any:
            enabled = bool(self.status.get("enabled"))
            state = str(self.status.get("state") or "").strip().lower()
            if not enabled or state == "disabled":
                self._add_body_hint(
                    "请先启用插件后再配置直播参数（或在插件卡片上启用插件）")
            elif state == "stopped" and self.license is None:
                self._add_body_hint(
                    "插件已启用，但当前独立设置窗口尚未加载插件运行态。"
                    "关闭并重新打开「桌宠设置」（或重启桌宠）后即可配置插件选项与许可。")
            elif self.license is None:
                self._add_body_hint("此插件没有可配置的设置项。")
            elif self._action_domain() is None:
                self._add_body_hint("启用插件功能后可开始试用并配置设置。")
        self._sync_field_visibility()
        self._body_layout.addStretch(1)

    def _add_body_hint(self, text: str) -> None:
        label = QLabel(text, self.body)
        label.setObjectName("settingHint")
        label.setWordWrap(True)
        self._body_layout.addWidget(label)

    def _build_custom_page(self, domain, holder: QWidget) -> None:
        layout = holder.layout()
        builder = getattr(domain, "build_page", None)
        try:
            if self._builder_accepts_positional(builder):
                content = builder(self.dialog)
            else:
                content = builder()
        except Exception as exc:  # noqa: BLE001
            log.exception("构建插件设置页失败：%s", getattr(domain, "id", ""))
            label = QLabel(f"构建插件设置页失败：{exc}", holder)
            label.setObjectName("settingHint")
            label.setWordWrap(True)
            layout.addWidget(label)
            return
        if not isinstance(content, QWidget):
            title = str(
                getattr(domain, "title", "") or getattr(domain, "id", "") or "插件设置")
            placeholder = QLabel(title, holder)
            placeholder.setObjectName("settingHint")
            placeholder.setWordWrap(True)
            layout.addWidget(placeholder)
            return
        layout.addWidget(content)

    @staticmethod
    def _builder_accepts_positional(builder) -> bool:
        try:
            signature = inspect.signature(builder)
        except (TypeError, ValueError):
            return True
        return any(
            parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.VAR_POSITIONAL,
            )
            for parameter in signature.parameters.values()
        )

    def _build_field_row(self, domain_index: int, domain, field: dict,
                         values: dict, statuses: dict) -> SettingRow:
        field_type = field["type"]
        key = field["key"]
        rkey = row_key(self.plugin_id, domain_index, key)
        initial = values.get(key, field.get("default"))
        status_label = None
        action_button = None
        line_edit = None
        if field_type == "bool":
            control = ToggleSwitch(self.body)
            control.setChecked(bool(initial))
            state = {"value": bool(initial), "reverting": False}
            control.toggled.connect(
                lambda checked, k=key, d=domain, st=state, c=control:
                self._commit_field(
                    k, bool(checked), d, st, lambda value: c.setChecked(bool(value)))
            )
        elif field_type == "choice":
            control = ModernSelect(self.body)
            for value, text in field["choices"]:
                control.addItem(text, value)
            index = control.findData(initial)
            control.setCurrentIndex(index if index >= 0 else 0)
            state = {"value": control.currentData(), "reverting": False}
            control.currentIndexChanged.connect(
                lambda _index, k=key, d=domain, st=state, c=control:
                self._commit_field(
                    k, c.currentData(), d, st, lambda value: self._revert_select(c, value))
            )
        elif field_type == "text":
            path_kind = str(field.get("path_kind") or "").strip().lower()
            placeholder = str(field.get("placeholder") or "").strip()
            if path_kind in ("file", "dir"):
                control = QWidget(self.body)
                h = QHBoxLayout(control)
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(6)
                line_edit = QLineEdit(control)
                line_edit.setText("" if initial is None else str(initial))
                line_edit.setClearButtonEnabled(True)
                if placeholder:
                    line_edit.setPlaceholderText(placeholder)
                browse_btn = QPushButton("浏览…", control)
                browse_btn.setObjectName(f"pluginPathBrowse_{self.plugin_id}_{key}")
                browse_btn.setAutoDefault(False)
                browse_btn.setDefault(False)
                h.addWidget(line_edit, 1)
                h.addWidget(browse_btn, 0)
                state = {"value": line_edit.text(), "reverting": False}
                line_edit.editingFinished.connect(
                    lambda k=key, d=domain, st=state, c=line_edit:
                    self._commit_field(
                        k, c.text(), d, st, lambda value: c.setText(str(value or "")),
                        line_edit=c)
                )
                browse_btn.clicked.connect(
                    lambda _checked=False, k=key, d=domain, st=state, c=line_edit,
                    pk=path_kind, lbl=field["label"]:
                    self._browse_path_field(k, d, st, c, pk, lbl)
                )
            else:
                line_edit = QLineEdit(self.body)
                line_edit.setText("" if initial is None else str(initial))
                line_edit.setClearButtonEnabled(True)
                if placeholder:
                    line_edit.setPlaceholderText(placeholder)
                control = line_edit
                state = {"value": line_edit.text(), "reverting": False}
                line_edit.editingFinished.connect(
                    lambda k=key, d=domain, st=state, c=line_edit:
                    self._commit_field(
                        k, c.text(), d, st, lambda value: c.setText(str(value or "")),
                        line_edit=c)
                )
        elif field_type == "int":
            control = BrowserSpinBox(self.body)
            control.setRange(int(field["min"]), int(field["max"]))
            suffix = str(field.get("suffix") or "")
            if suffix:
                control.setSuffix(suffix)
            try:
                number = int(initial)
            except (TypeError, ValueError):
                number = int(field["min"])
            number = max(int(field["min"]), min(int(field["max"]), number))
            control.setValue(number)
            state = {"value": int(control.value()), "reverting": False}
            control.valueChanged.connect(
                lambda new_value, k=key, d=domain, st=state, c=control:
                self._commit_field(
                    k, int(new_value), d, st, lambda value: c.setValue(int(value)))
            )
        else:
            control = QWidget(self.body)
            layout = QHBoxLayout(control)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            action_button = QPushButton(field["button_text"], control)
            action_button.setObjectName(f"pluginActionButton_{self.plugin_id}_{key}")
            action_button.setAutoDefault(False)
            action_button.setDefault(False)
            status_label = QLabel(str(statuses.get(key, "")), control)
            status_label.setObjectName(f"pluginActionStatus_{self.plugin_id}_{key}")
            status_label.setProperty("pluginActionRowStatus", True)
            status_label.setWordWrap(True)
            layout.addWidget(action_button, 0)
            layout.addWidget(status_label, 1)
            if callable(getattr(domain, "run_action", None)):
                action_button.clicked.connect(
                    lambda _checked=False, d=domain, k=key: self._trigger_action(d, k))
            else:
                action_button.setEnabled(False)
                action_button.setToolTip(UNSUPPORTED_ACTION_MESSAGE)
            state = {"value": None, "reverting": False}
        row = SettingRow(
            rkey, field["label"], field["hint"], control, self.body,
            stacked=(field_type == "action"),
        )
        self.rows[rkey] = row
        entry = {
            "domain": domain, "field": field, "control": control,
            "line_edit": line_edit, "action_button": action_button,
            "row": row, "state": state, "rkey": rkey, "status_label": status_label,
        }
        self._field_entries.append(entry)
        if field_type == "action":
            self._apply_action_status_ui(entry, str(statuses.get(key, "")))
        return row

    def _browse_path_field(self, field_key: str, domain, state: dict,
                           edit: QLineEdit, path_kind: str, label: str) -> None:
        current = edit.text().strip()
        if path_kind == "dir":
            selected = QFileDialog.getExistingDirectory(self, f"选择 {label}", current)
        else:
            selected, _flt = QFileDialog.getOpenFileName(
                self, f"选择 {label}", current, "可执行文件 (*.exe);;所有文件 (*)")
        chosen = str(selected or "").strip()
        if not chosen:
            return
        edit.setText(chosen)
        self._commit_field(
            field_key, chosen, domain, state,
            lambda value: edit.setText(str(value or "")),
            line_edit=edit,
        )

    @staticmethod
    def _action_status_tone(text: str) -> str:
        clean = str(text or "").strip()
        if not clean:
            return "muted"
        if clean.startswith("正在"):
            return "busy"
        if any(m in clean for m in ("失败", "错误", "无效", "未安装", "未就绪", "未选择", "不能为空", "不正确")):
            return "error"
        if any(m in clean for m in ("已保存", "成功", "完成", "已启动", "已清除", "已停止", "已就绪")):
            return "ok"
        return "muted"

    def _apply_action_status_ui(self, entry: dict[str, Any], text: str) -> None:
        label = entry.get("status_label")
        button = entry.get("action_button")
        clean = str(text or "")
        tone = self._action_status_tone(clean)
        if label is not None and shiboken6.isValid(label):
            if label.text() != clean:
                label.setText(clean)
            if label.property("tone") != tone:
                label.setProperty("tone", tone)
                self._repolish(label)
        if button is not None and shiboken6.isValid(button):
            can_run = callable(getattr(entry.get("domain"), "run_action", None))
            button.setEnabled(can_run and tone != "busy")

    def _sync_field_visibility(self) -> None:
        values_by_domain: dict[int, dict[str, Any]] = {}
        for entry in self._field_entries:
            if entry["field"].get("type") == "action":
                continue
            dkey = id(entry["domain"])
            values_by_domain.setdefault(dkey, {})[entry["field"]["key"]] = entry["state"]["value"]
        for entry in self._field_entries:
            visible_when = entry["field"].get("visible_when")
            row = entry.get("row")
            if not visible_when or row is None or not shiboken6.isValid(row):
                continue
            current_values = values_by_domain.get(id(entry["domain"]), {})
            visible = all(
                current_values.get(dep_key) in allowed
                for dep_key, allowed in visible_when.items()
            )
            row.setVisible(visible)
        for item in self._sections:
            section = item.get("section")
            rows = item.get("rows") or ()
            if section is None or not shiboken6.isValid(section):
                continue
            any_visible = any(
                shiboken6.isValid(r) and not r.isHidden() for r in rows
            )
            section.setVisible(any_visible)

    @staticmethod
    def _revert_select(control: ModernSelect, value) -> None:
        if control.findData(value) >= 0:
            control.setCurrentData(value)
            return
        control.blockSignals(True)
        try:
            control.setCurrentIndex(0)
        finally:
            control.blockSignals(False)

    # ------------------------------------------------------------ 写盘与刷新

    def _commit_field(self, field_key: str, new_value, domain, state: dict,
                      revert_fn, *, line_edit: QLineEdit | None = None) -> bool:
        if state["reverting"]:
            return False
        if new_value == state["value"]:
            return False
        apply_fn = getattr(domain, "apply", None)
        ok = True
        message = ""
        result = None
        if not callable(apply_fn):
            ok = False
            message = "插件未提供保存实现"
        else:
            try:
                result = apply_fn({field_key: new_value})
                if isinstance(result, Mapping) and result.get("ok") is False:
                    ok = False
                    message = str(result.get("message") or "保存失败")
            except Exception as exc:  # noqa: BLE001
                log.exception("写入插件设置失败：%s/%s", self.plugin_id, field_key)
                ok = False
                message = _friendly_error(exc)
        if ok:
            final_value = new_value
            normalized = False
            if (
                line_edit is not None
                and isinstance(result, Mapping)
                and field_key in result
                and isinstance(new_value, str)
            ):
                returned = str(result.get(field_key) or "")
                if returned != new_value:
                    final_value = returned
                    normalized = True
                    if shiboken6.isValid(line_edit):
                        line_edit.blockSignals(True)
                        try:
                            line_edit.setText(returned)
                        finally:
                            line_edit.blockSignals(False)
            state["value"] = final_value
            self._sync_field_visibility()
            if normalized and final_value:
                self._show_message(f"已自动提取并保存：{final_value}", tone="ok")
            else:
                self._show_message("")
            return True
        state["reverting"] = True
        try:
            revert_fn(state["value"])
        except Exception:  # noqa: BLE001
            log.debug("回滚插件字段控件失败", exc_info=True)
        finally:
            state["reverting"] = False
        self._show_message(f"保存失败：{message}", tone="error")
        return False

    def _reload_values(self) -> None:
        values_cache: dict[int, dict[str, Any]] = {}
        statuses_cache: dict[int, dict[str, str]] = {}
        for entry in self._field_entries:
            domain = entry["domain"]
            cache_key = id(domain)
            if cache_key not in values_cache:
                values_cache[cache_key] = self._read_domain_values(domain)
                statuses_cache[cache_key] = self._read_action_status(domain)
            field_type = entry["field"]["type"]
            control = entry["control"]
            state = entry["state"]
            key = entry["field"]["key"]
            if field_type == "action":
                self._apply_action_status_ui(
                    entry, str(statuses_cache[cache_key].get(key, "")))
                continue
            values = values_cache[cache_key]
            latest = values.get(key, entry["field"].get("default"))
            if field_type == "bool":
                control.blockSignals(True)
                try:
                    control.setChecked(bool(latest))
                finally:
                    control.blockSignals(False)
                state["value"] = bool(latest)
            elif field_type == "choice":
                control.blockSignals(True)
                try:
                    if control.findData(latest) >= 0:
                        control.setCurrentData(latest)
                    else:
                        control.setCurrentIndex(0)
                finally:
                    control.blockSignals(False)
                state["value"] = control.currentData()
            elif field_type == "text":
                edit = entry.get("line_edit") or control
                edit.blockSignals(True)
                try:
                    edit.setText("" if latest is None else str(latest))
                finally:
                    edit.blockSignals(False)
                state["value"] = edit.text()
            elif field_type == "int":
                try:
                    number = int(latest)
                except (TypeError, ValueError):
                    number = int(entry["field"]["min"])
                number = max(
                    int(entry["field"]["min"]), min(int(entry["field"]["max"]), number))
                control.blockSignals(True)
                try:
                    control.setValue(number)
                finally:
                    control.blockSignals(False)
                state["value"] = int(control.value())
        self._sync_field_visibility()

    def _show_message(self, text: str, *, tone: str = "") -> None:
        if self.message_label is None:
            return
        clean = str(text or "")
        if not clean:
            self.message_label.setText("")
            self.message_label.setProperty("tone", "")
            self.message_label.hide()
            return
        resolved_tone = str(tone or "").strip().lower()
        if not resolved_tone:
            if any(marker in clean for marker in ("失败", "无效", "错误", "不支持", "拒绝", "无法")):
                resolved_tone = "error"
            else:
                resolved_tone = "ok"
        self.message_label.setText(clean)
        self.message_label.setProperty("tone", resolved_tone)
        self._repolish(self.message_label)
        self.message_label.show()

    def _sync_header_activate_button(self) -> None:
        if self.header_activate_button is None:
            self.activate_button = None
            return
        action_domain = self._action_domain()
        state = self.license.get("state") if isinstance(self.license, Mapping) else None
        can_activate = bool(
            self.license is not None
            and action_domain is not None
            and state != "licensed"
            and self.license.get("can_activate", True)
        )
        self.header_activate_button.setVisible(can_activate)
        self.activate_button = self.header_activate_button if can_activate else None

    def _sync_restart_button(self) -> None:
        if self.restart_button is None:
            return
        can_restart = (
            not self.standalone
            and bool(self.status.get("enabled"))
            and callable(getattr(self.plugin_host, "restart_plugin", None))
        )
        self.restart_button.setVisible(can_restart)

    def _rebuild_fields(self) -> None:
        self.rows.clear()
        self._field_entries.clear()
        self._sections.clear()
        self._clear_layout(self._body_layout)
        self._build_fields()

    @staticmethod
    def _format_metrics_summary(runtime: Any) -> str:
        if not isinstance(runtime, Mapping):
            return ""
        metrics = runtime.get("metrics")
        if not isinstance(metrics, Mapping):
            return ""
        counters = metrics.get("counters")
        if not isinstance(counters, Mapping):
            return ""
        received = int(counters.get("received") or counters.get("events_received") or 0)
        submitted = int(counters.get("proposals_submitted") or 0)
        dropped = int(counters.get("dropped_total") or 0)
        if dropped <= 0:
            dropped = sum(
                int(v or 0) for k, v in counters.items()
                if str(k).startswith("drop_") and isinstance(v, (int, float))
            )
        if received <= 0 and submitted <= 0 and dropped <= 0:
            return ""
        return f"本场弹幕：收到 {received} 条 · 回复 {submitted} 次 · 过滤 {dropped} 条"

    def _refresh_runtime_summary(self) -> None:
        """顶部运行摘要：直播连接状态 + 本场统计 + 最新一条不重复诊断。"""
        if self.runtime_summary is None:
            return
        view = source_status_view(self.status, self.runtime)
        if view is not None:
            self.source_summary_label.setText(view["text"])
            self.source_summary_label.setProperty("tone", view["tone"])
            self.source_summary_label.setToolTip(
                "\n".join(part for part in (view["text"], view.get("hint", "")) if part))
            self.source_summary_label.show()
            self.source_summary_label.style().unpolish(self.source_summary_label)
            self.source_summary_label.style().polish(self.source_summary_label)
        else:
            self.source_summary_label.setText("")
            self.source_summary_label.hide()
        metrics_text = self._format_metrics_summary(self.runtime)
        if self.metrics_summary_label is not None:
            if metrics_text:
                self.metrics_summary_label.setText(metrics_text)
                self.metrics_summary_label.show()
            else:
                self.metrics_summary_label.setText("")
                self.metrics_summary_label.hide()
        diag_text = ""
        diagnostics = self.status.get("diagnostics")
        if isinstance(diagnostics, list):
            for item in reversed(diagnostics):
                if isinstance(item, Mapping):
                    code = str(item.get("code") or "").strip()
                    message = str(item.get("message") or "").strip()
                    candidate = f"{code}：{message}" if code and message else (message or code)
                elif item:
                    candidate = str(item)
                else:
                    continue
                if candidate:
                    diag_text = f"最新诊断：{candidate}"
                    break
        if diag_text:
            self.diagnostic_summary_label.setText(diag_text)
            self.diagnostic_summary_label.show()
        else:
            self.diagnostic_summary_label.setText("")
            self.diagnostic_summary_label.hide()
        self._last_diagnostic_key = diag_text
        self.runtime_summary.setVisible(
            (view is not None) or bool(metrics_text) or bool(diag_text))

    def _reload_action_statuses(self) -> None:
        statuses_cache: dict[int, dict[str, str]] = {}
        for entry in self._field_entries:
            if entry["field"].get("type") != "action":
                continue
            domain = entry["domain"]
            cache_key = id(domain)
            if cache_key not in statuses_cache:
                statuses_cache[cache_key] = self._read_action_status(domain)
            text = str(statuses_cache[cache_key].get(entry["field"]["key"], ""))
            prev_text = str(entry.get("last_status_text") or "")
            prev_tone = self._action_status_tone(prev_text)
            new_tone = self._action_status_tone(text)
            entry["last_status_text"] = text
            self._apply_action_status_ui(entry, text)
            if prev_tone == "busy" and new_tone in ("ok", "error") and text:
                self._show_message(text, tone=new_tone)

    def _poll_status(self) -> None:
        """可见期间周期刷新动作状态与运行摘要（不重建控件，避免打断输入）。"""
        self._refresh_action_status()

    def _refresh_action_status(self) -> None:
        latest_status = self._read_status()
        if latest_status:
            self.status = latest_status
        previous_runtime = self.runtime
        self.runtime = self._read_runtime()
        self._update_header_badges()
        self._refresh_runtime_summary()
        self._reload_action_statuses()
        def _license_state(runtime) -> Any:
            if not isinstance(runtime, Mapping):
                return None
            lic = runtime.get("license")
            return lic.get("state") if isinstance(lic, Mapping) else None

        if _license_state(previous_runtime) != _license_state(self.runtime):
            self.refresh_state()

    def refresh_state(self) -> None:
        latest_status = self._read_status()
        if latest_status:
            self.status = latest_status
        self.runtime = self._read_runtime()
        self.license = license_view(self._manifest_license(), self.runtime)
        self._update_header_badges()
        self._populate_license_card()
        self._refresh_runtime_summary()

    def _update_header_badges(self) -> None:
        signed = bool(self.status.get("signature_verified"))
        if self.signature_badge is not None:
            self.signature_badge.setText("已验签" if signed else "未验签")
            self.signature_badge.setProperty("tone", "ok" if signed else "warn")
            self.signature_badge.setToolTip(
                "插件包已通过 Ed25519 签名与内容完整性校验" if signed
                else "插件包未通过签名校验")
            self._repolish(self.signature_badge)
        if self.state_badge is not None:
            state_text, state_tone = plugin_state_badge(self.status)
            self.state_badge.setText(state_text)
            self.state_badge.setProperty("tone", state_tone)
            self.state_badge.setToolTip(plugin_state_tooltip(self.status))
            self._repolish(self.state_badge)
        self._sync_header_activate_button()
        self._sync_restart_button()

    # ------------------------------------------------------------ 交互

    def _restart_plugin(self) -> bool:
        restart_fn = getattr(self.plugin_host, "restart_plugin", None)
        if not callable(restart_fn):
            self._show_message("当前环境不支持直接重启插件。", tone="error")
            return False
        self._flush_pending_text_fields()
        if self.restart_button is not None:
            self.restart_button.setEnabled(False)
        try:
            restart_fn(self.plugin_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("弹窗内重启插件失败：%s", self.plugin_id)
            self._show_message(_friendly_error(exc), tone="error")
            return False
        finally:
            if self.restart_button is not None and shiboken6.isValid(self.restart_button):
                self.restart_button.setEnabled(True)
        self.domains = self._collect_domains()
        latest_status = self._read_status()
        if latest_status:
            self.status = latest_status
        self.runtime = self._read_runtime()
        self.license = license_view(self._manifest_license(), self.runtime)
        self._rebuild_fields()
        self.refresh_state()
        if str(self.status.get("state") or "").strip().lower() == "fault":
            reason = str(self.status.get("error") or "").strip()
            self._show_message(
                f"插件重启失败：{reason}" if reason else "插件重启失败，请查看诊断信息。",
                tone="error",
            )
            return False
        self._show_message("插件已重启。", tone="ok")
        return True

    def _confirm_uninstall(self) -> bool:
        name = self._plugin_name()
        reply = QMessageBox.question(
            self,
            f"卸载插件 · {name}",
            f"确定卸载插件「{name}」吗？\n\n"
            "卸载后会立即停用并删除插件程序文件，但会保留你的插件设置与许可信息。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _uninstall_plugin(self) -> bool:
        uninstall_fn = getattr(self.plugin_host, "uninstall_plugin", None)
        if not callable(uninstall_fn):
            self._show_message("当前环境不支持卸载插件。", tone="error")
            return False
        if not self._confirm_uninstall():
            return False
        try:
            result = uninstall_fn(self.plugin_id, keep_data=True)
        except Exception as exc:  # noqa: BLE001
            log.exception("卸载插件失败：%s", self.plugin_id)
            self._show_message(_friendly_error(exc), tone="error")
            return False
        if isinstance(result, Mapping) and result.get("ok") is False:
            self._show_message(
                str(result.get("message") or "卸载插件失败。"), tone="error")
            return False
        self._uninstalled = True
        self.accept()
        return True

    def _start_trial(self) -> None:
        domain = self._action_domain()
        if domain is None:
            self._show_message(UNSUPPORTED_ACTION_MESSAGE, tone="error")
            return
        result = call_run_action(domain, "start_trial", parent=self)
        self._show_message(
            str(result.get("message") or ""),
            tone="ok" if result.get("ok") else "error",
        )
        self._reload_values()
        self.refresh_state()

    def _submit_activation(self, code: str) -> dict[str, Any]:
        domain = self._action_domain()
        if domain is None:
            return {"ok": False, "message": UNSUPPORTED_ACTION_MESSAGE}
        result = call_run_action(
            domain, "activate_license", parent=self, value=code, with_value=True)
        self._last_activation_result = dict(result)
        return dict(result)

    def _open_activation(self) -> None:
        activation = PluginActivationDialog(
            self, self._plugin_name(), self.license or {}, self._submit_activation)
        try:
            if activation.exec() == QDialog.DialogCode.Accepted:
                self._reload_values()
                self.refresh_state()
                self._show_message(
                    str(self._last_activation_result.get("message") or ""),
                    tone="ok",
                )
        finally:
            activation.deleteLater()

    def _trigger_action(self, domain, key: str) -> None:
        result = call_run_action(domain, key, parent=self)
        message = str(result.get("message") or "")
        if not result.get("ok") and not message:
            message = "操作失败。"
        self._show_message(message, tone="ok" if result.get("ok") else "error")
        self._reload_values()
        self.refresh_state()

    # ------------------------------------------------------------ 倒计时/生命周期

    def _sync_timer(self) -> None:
        active = bool(
            self.license is not None
            and self.license.get("state") == "trial"
            and float(self.license.get("remaining_seconds") or 0.0) > 0
            and self.isVisible()
        )
        if active:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _on_tick(self) -> None:
        if self.license is None or self.license.get("state") != "trial":
            self._timer.stop()
            return
        elapsed = time.monotonic() - self._license_t0
        remaining = max(
            0.0, float(self.license.get("remaining_seconds") or 0.0) - elapsed)
        if remaining <= 0:
            self._timer.stop()
            self.refresh_state()
            return
        label = format_remaining(remaining)
        self.license["remaining_seconds"] = remaining
        if self.license_badge is not None:
            self.license_badge.setText(f"试用中 · {label}")
        if self.license_detail is not None:
            self.license_detail.setText(
                f"试用中 · 剩余 {label}"
                f"（{format_duration(self.license['trial_seconds'])} 全功能试用）")
        self._license_t0 = time.monotonic()

    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        self.refresh_state()
        if not self._poll_timer.isActive():
            self._poll_timer.start()

    def hideEvent(self, event):  # noqa: N802 - Qt API
        self._timer.stop()
        self._poll_timer.stop()
        super().hideEvent(event)

    def _flush_pending_text_fields(self) -> None:
        """关窗前把仍持有焦点的文本输入框提交给插件，避免点 X/Esc 时静默丢输入。"""
        if self._uninstalled:
            return
        for entry in self._field_entries:
            field = entry.get("field") or {}
            if field.get("type") != "text":
                continue
            control = entry.get("line_edit") or entry.get("control")
            state = entry.get("state")
            domain = entry.get("domain")
            if not isinstance(control, QLineEdit) or not shiboken6.isValid(control):
                continue
            current = control.text()
            if state is not None and current != state.get("value"):
                self._commit_field(
                    field["key"], current, domain, state,
                    lambda value, c=control: c.setText(str(value or "")),
                    line_edit=control,
                )

    def closeEvent(self, event):  # noqa: N802 - Qt API
        self._flush_pending_text_fields()
        self._timer.stop()
        self._poll_timer.stop()
        super().closeEvent(event)

    def done(self, result):  # noqa: N802 - Qt API
        self._flush_pending_text_fields()
        self._timer.stop()
        self._poll_timer.stop()
        super().done(result)


class PluginActivationDialog(QDialog):
    """输入离线激活码弹窗：验签由插件 activate_license 动作完成。"""

    def __init__(self, parent, plugin_name: str, license_doc: Mapping | None, submit):
        super().__init__(parent)
        self._submit = submit
        self._plugin_name = str(plugin_name or "").strip()
        self.setObjectName("pluginActivationDialog")
        self.setModal(True)
        self.setWindowTitle(f"激活 {self._plugin_name}")
        self.setProperty("modernStyle", True)
        if parent is not None:
            style = parent.styleSheet()
            if style:
                self.setStyleSheet(style)
            self.setProperty("settingsDark", parent.property("settingsDark"))
        self.resize(520, 220)
        self.setMinimumWidth(460)
        self.input = None
        self.paste_button = None
        self.error_label = None
        self.confirm_button = None
        self.cancel_button = None
        self._build_ui(license_doc if isinstance(license_doc, Mapping) else {})

    def _build_ui(self, license_doc: Mapping) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title = QLabel(f"激活 {self._plugin_name}", self)
        title.setObjectName("pluginSettingsTitle")
        layout.addWidget(title)
        intro = QLabel("输入购买后获得的激活码（以 DSHL1. 开头）", self)
        intro.setObjectName("settingHint")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        prompt = str(license_doc.get("purchase_prompt") or "").strip()
        contact = str(license_doc.get("contact") or "").strip()
        if prompt or contact:
            extra = QLabel("\n".join(part for part in (prompt, contact) if part), self)
            extra.setObjectName("settingHint")
            extra.setWordWrap(True)
            layout.addWidget(extra)
        input_row = QHBoxLayout()
        input_row.setContentsMargins(0, 0, 0, 0)
        input_row.setSpacing(6)
        self.input = QLineEdit(self)
        self.input.setObjectName("pluginActivationInput")
        self.input.setPlaceholderText("DSHL1.…")
        self.input.setClearButtonEnabled(True)
        self.input.textChanged.connect(self._on_text_changed)
        self.input.returnPressed.connect(self._on_return_pressed)
        input_row.addWidget(self.input, 1)
        self.paste_button = QPushButton("粘贴", self)
        self.paste_button.setObjectName("pluginActivationPaste")
        self.paste_button.setAutoDefault(False)
        self.paste_button.setDefault(False)
        self.paste_button.setToolTip("从剪贴板粘贴激活码并自动去除换行与首尾空白")
        self.paste_button.clicked.connect(lambda _checked=False: self._paste_code())
        input_row.addWidget(self.paste_button, 0)
        layout.addLayout(input_row)
        self.error_label = QLabel("", self)
        self.error_label.setObjectName("pluginActivationError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setObjectName("pluginActivationCancel")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(False)
        self.cancel_button.clicked.connect(lambda _checked=False: self.reject())
        buttons.addWidget(self.cancel_button)
        self.confirm_button = QPushButton("激活", self)
        self.confirm_button.setObjectName("pluginActivationConfirm")
        self.confirm_button.setDefault(True)
        self.confirm_button.setAutoDefault(True)
        self.confirm_button.setEnabled(False)
        self.confirm_button.clicked.connect(lambda _checked=False: self.submit_code())
        buttons.addWidget(self.confirm_button)
        layout.addLayout(buttons)

    def _paste_code(self) -> None:
        clipboard = QApplication.clipboard()
        raw = clipboard.text() if clipboard is not None else ""
        cleaned = "".join(str(raw or "").split())
        if not cleaned:
            self._show_error("剪贴板中没有激活码文本")
            return
        self.input.setText(cleaned)
        self.input.setFocus()

    def _on_text_changed(self, text: str) -> None:
        if self.confirm_button is not None:
            self.confirm_button.setEnabled(bool(str(text or "").strip()))
        if self.error_label is not None and self.error_label.text():
            self.error_label.clear()
            self.error_label.hide()

    def _on_return_pressed(self) -> None:
        if self.confirm_button is not None and self.confirm_button.isEnabled():
            self.submit_code()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(str(message or "激活失败"))
        self.error_label.show()

    def submit_code(self) -> bool:
        code = "".join(self.input.text().splitlines()).strip()
        if not code:
            self._show_error("请输入激活码")
            return False
        if self.confirm_button is not None:
            self.confirm_button.setEnabled(False)
        if self.paste_button is not None:
            self.paste_button.setEnabled(False)
        accepted = False
        try:
            try:
                result = self._submit(code)
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "message": _friendly_error(exc)}
            ok = False
            message = ""
            if isinstance(result, Mapping):
                ok = bool(result.get("ok"))
                message = str(result.get("message") or "")
            if ok:
                accepted = True
                self.accept()
                return True
            self._show_error(message or "激活失败")
            return False
        finally:
            if not accepted:
                if self.confirm_button is not None and shiboken6.isValid(self.confirm_button):
                    self.confirm_button.setEnabled(bool(self.input.text().strip()))
                if self.paste_button is not None and shiboken6.isValid(self.paste_button):
                    self.paste_button.setEnabled(True)
