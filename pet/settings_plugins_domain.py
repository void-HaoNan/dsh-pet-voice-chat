# -*- coding: utf-8 -*-
"""设置页「插件」独立侧栏域：图标卡片列表、安装/启停、设置/激活弹窗与更新源入口。"""
from __future__ import annotations

import logging
from collections.abc import Mapping

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__ as CORE_VERSION
from .plugin_api import PLUGIN_TRUSTED_PUBLIC_KEY
from .plugin_card import PluginCard, load_plugin_icon, source_status_view
from .plugin_settings_dialog import (
    UNSUPPORTED_ACTION_MESSAGE,
    PluginActivationDialog,
    PluginSettingsDialog,
    call_run_action,
)
from .plugin_update_panel import (
    PluginUpdatesDialog,
    cached_plugin_status,
    update_items_by_plugin,
)

log = logging.getLogger(__name__)

_PAGE_HINT = "管理已安装插件；点「设置」配置插件自己的选项。"
_EMPTY_TEXT = "尚未安装插件。安装插件包后，可在这里配置功能与许可。"

__all__ = ["PluginsDomain", "build_domain"]


def _card_source_status(status: Mapping, runtime) -> dict | None:
    view = source_status_view(status, runtime)
    if view is None:
        return None
    return dict(view)


class PluginsDomain(QWidget):
    """「插件」域页：工具条 + 单列图标卡片 + 空态 + 许可倒计时。"""

    def __init__(self, dialog, config, plugin_host, *, standalone: bool = False,
                 on_changed=None, owned_host=None, update_manager=None,
                 plugin_fetcher=None):
        super().__init__(dialog)
        self.setObjectName("settingsDomainPlugins")
        self.dialog = dialog
        self.config = config
        self.plugin_host = plugin_host
        self.standalone = bool(standalone)
        self._on_changed = on_changed
        self._owned_host = owned_host
        self._update_manager_injected = update_manager
        self._plugin_fetcher = plugin_fetcher
        self.plugin_cards: dict[str, dict] = {}
        self._update_items: dict[str, dict] = {}
        self._action_message = ""
        self._last_activation_message = ""
        self.empty_card = None
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick_licenses)
        self._build_ui()
        self._rebuild_cards()

    # ------------------------------------------------------------ 构建

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        page_hint = QLabel(_PAGE_HINT, self)
        page_hint.setObjectName("pluginPageHint")
        page_hint.setWordWrap(True)
        layout.addWidget(page_hint)

        panel = QWidget(self)
        panel.setObjectName("pluginsPanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.install_zip_button = QPushButton("安装插件包…", panel)
        self.install_zip_button.setObjectName("pluginInstallZipButton")
        self.install_zip_button.setAutoDefault(False)
        self.install_zip_button.clicked.connect(lambda _checked=False: self._choose_zip())
        self.install_dir_button = QPushButton("从文件夹安装…", panel)
        self.install_dir_button.setObjectName("pluginInstallDirButton")
        self.install_dir_button.setAutoDefault(False)
        self.install_dir_button.clicked.connect(lambda _checked=False: self._choose_dir())
        self.refresh_button = QPushButton("刷新", panel)
        self.refresh_button.setObjectName("pluginRefreshButton")
        self.refresh_button.setAutoDefault(False)
        self.refresh_button.clicked.connect(lambda _checked=False: self.refresh())
        toolbar.addWidget(self.install_zip_button)
        toolbar.addWidget(self.install_dir_button)
        toolbar.addWidget(self.refresh_button)
        toolbar.addStretch(1)
        self.update_source_button = QPushButton("更新源设置…", panel)
        self.update_source_button.setObjectName("pluginUpdateSourceButton")
        self.update_source_button.setAutoDefault(False)
        self.update_source_button.clicked.connect(
            lambda _checked=False: self._open_update_source())
        toolbar.addWidget(self.update_source_button)
        panel_layout.addLayout(toolbar)

        self.action_status_label = QLabel("", panel)
        self.action_status_label.setObjectName("pluginActionStatus")
        self.action_status_label.setWordWrap(True)
        self.action_status_label.hide()
        panel_layout.addWidget(self.action_status_label)

        self.list_host = QWidget(panel)
        self.list_host.setObjectName("pluginListHost")
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(10)
        panel_layout.addWidget(self.list_host)
        layout.addWidget(panel)
        layout.addStretch(1)

    def _set_action_status(self, text: str, tone: str = "") -> None:
        self._action_message = str(text or "")
        self.action_status_label.setText(self._action_message)
        clean_tone = str(tone or "").strip()
        if not clean_tone and self._action_message:
            if any(k in self._action_message for k in ("失败", "错误", "无法", "无效")):
                clean_tone = "error"
            elif any(k in self._action_message for k in ("重新打开", "重启")):
                clean_tone = "warn"
            elif any(k in self._action_message for k in ("已安装", "已更新", "已激活", "已卸载", "已重启")):
                clean_tone = "ok"
        if self.action_status_label.property("tone") != clean_tone:
            self.action_status_label.setProperty("tone", clean_tone)
            style = self.action_status_label.style()
            if style is not None:
                style.unpolish(self.action_status_label)
                style.polish(self.action_status_label)
        self.action_status_label.setVisible(bool(self._action_message))

    def _build_empty_state(self) -> QFrame:
        card = QFrame(self.list_host)
        card.setObjectName("pluginEmptyCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)
        icon = QLabel(card)
        icon.setObjectName("pluginEmptyIcon")
        icon.setFixedSize(48, 48)
        icon.setPixmap(load_plugin_icon("", "", "插件", "plugin"))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignHCenter)
        title = QLabel("尚未安装插件", card)
        title.setObjectName("pluginEmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        hint = QLabel(_EMPTY_TEXT, card)
        hint.setObjectName("settingHint")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        zip_button = QPushButton("安装插件包…", card)
        zip_button.setObjectName("pluginEmptyInstallZipButton")
        zip_button.setAutoDefault(False)
        zip_button.clicked.connect(lambda _checked=False: self._choose_zip())
        dir_button = QPushButton("从文件夹安装…", card)
        dir_button.setObjectName("pluginEmptyInstallDirButton")
        dir_button.setAutoDefault(False)
        dir_button.clicked.connect(lambda _checked=False: self._choose_dir())
        actions.addWidget(zip_button)
        actions.addWidget(dir_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        return card

    # ------------------------------------------------------------ 卡片重建

    def _notify_changed(self) -> None:
        callback = self._on_changed
        if callable(callback):
            try:
                callback()
            except Exception:  # noqa: BLE001
                log.debug("插件变更回调失败", exc_info=True)

    def _clear_cards(self) -> None:
        self.plugin_cards = {}
        self.empty_card = None
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _plugin_domains(self, host, plugin_id: str) -> list:
        getter = getattr(host, "settings_domains", None)
        if not callable(getter):
            return []
        try:
            domains = list(getter() or [])
        except Exception:  # noqa: BLE001
            log.debug("读取插件设置域失败", exc_info=True)
            return []
        return [
            domain for domain in domains
            if str(getattr(domain, "plugin_id", "") or "") == plugin_id
        ]

    def _runtime_status(self, plugin_id: str):
        fn = getattr(self.plugin_host, "plugin_runtime_status", None)
        if not callable(fn):
            return None
        try:
            data = fn(plugin_id)
        except Exception:  # noqa: BLE001
            log.debug("读取插件运行状态失败", exc_info=True)
            return None
        return data if isinstance(data, Mapping) else None

    def _read_update_items(self) -> dict[str, dict]:
        status = cached_plugin_status(
            self.config, plugin_host=self.plugin_host,
            manager=self._update_manager_injected, fetcher=self._plugin_fetcher)
        return update_items_by_plugin(status)

    def _update_source_button_text(self) -> None:
        count = len(self._update_items)
        self.update_source_button.setText(
            f"更新源设置…（{count}）" if count else "更新源设置…")

    def _rebuild_cards(self) -> None:
        host = self.plugin_host
        if host is None:
            return
        discover = getattr(host, "discover", None)
        if callable(discover):
            try:
                discover()
            except Exception:  # noqa: BLE001
                log.debug("插件发现失败", exc_info=True)
        self._clear_cards()
        try:
            status_doc = host.status() if callable(getattr(host, "status", None)) else {}
        except Exception:  # noqa: BLE001
            status_doc = {}
        plugins = (
            list(status_doc.get("plugins") or [])
            if isinstance(status_doc, Mapping) else []
        )
        self._update_items = self._read_update_items()
        self._update_source_button_text()
        if not plugins:
            self.empty_card = self._build_empty_state()
            self.list_layout.addWidget(self.empty_card)
        else:
            for status in plugins:
                if isinstance(status, dict):
                    self.list_layout.addWidget(self._build_card(status))
        self._sync_timer()

    def _build_card(self, status: dict) -> PluginCard:
        host = self.plugin_host
        plugin_id = str(status.get("id") or "").strip()
        runtime = self._runtime_status(plugin_id)
        status = dict(status)
        source = _card_source_status(status, runtime)
        if source:
            status["source"] = source
        domains = self._plugin_domains(host, plugin_id)
        has_run_action = any(
            callable(getattr(domain, "run_action", None)) for domain in domains)
        manifest_license = (
            status.get("license") if isinstance(status.get("license"), Mapping) else None)
        item = self._update_items.get(plugin_id)
        card = PluginCard(
            status,
            runtime=runtime,
            manifest_license=manifest_license,
            update_item=item,
            on_toggle_enabled=self._toggle_plugin,
            on_toggle_feature=self._toggle_feature,
            on_open_settings=self._open_settings,
            on_start_trial=(self._start_trial if has_run_action else None),
            on_activate=(self._open_activation if has_run_action else None),
            on_update=(self._update_plugin if item is not None else None),
            on_restart=(self._restart_plugin if not self.standalone else None),
            parent=self.list_host,
        )
        self.plugin_cards[plugin_id] = {
            "card": card,
            "enabled": card.enabled_toggle,
            "features": card.feature_toggles,
            "status": status,
        }
        return card

    def refresh(self) -> None:
        self._rebuild_cards()
        self._notify_changed()

    # ------------------------------------------------------------ 许可倒计时

    def _sync_timer(self) -> None:
        has_live_status = any(
            bool(getattr(info.get("card"), "_source_view", None))
            for info in self.plugin_cards.values()
        )
        needs = has_live_status or any(
            bool(getattr(info.get("card"), "needs_license_tick", lambda: False)())
            for info in self.plugin_cards.values()
        )
        if needs and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _refresh_source_statuses(self) -> None:
        visible_changed = False
        for plugin_id, info in list(self.plugin_cards.items()):
            card = info.get("card")
            updater = getattr(card, "update_source_status", None)
            if not callable(updater):
                continue
            before = bool(getattr(card, "_source_view", None))
            try:
                updater(self._runtime_status(plugin_id))
            except Exception:  # noqa: BLE001
                log.debug("刷新插件直播状态失败：%s", plugin_id, exc_info=True)
            if before != bool(getattr(card, "_source_view", None)):
                visible_changed = True
        if visible_changed:
            self._sync_timer()

    def _tick_licenses(self) -> None:
        self._refresh_source_statuses()
        expired = False
        for info in list(self.plugin_cards.values()):
            card = info.get("card")
            ticker = getattr(card, "tick_license", None)
            if callable(ticker):
                try:
                    if ticker():
                        expired = True
                except Exception:  # noqa: BLE001
                    log.debug("插件许可倒计时更新失败", exc_info=True)
        if expired:
            self.refresh()
        else:
            self._sync_timer()

    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event):  # noqa: N802 - Qt API
        self._timer.stop()
        super().hideEvent(event)

    # ------------------------------------------------------------ 卡片动作

    def _restart_plugin(self, plugin_id: str) -> bool:
        host = self.plugin_host
        self._set_action_status("")
        restart = getattr(host, "restart_plugin", None)
        if not callable(restart):
            self._set_action_status("当前宿主不支持重启插件。", tone="warn")
            return False
        try:
            ok = bool(restart(plugin_id))
        except Exception as exc:  # noqa: BLE001
            ok = False
            self._set_action_status(f"重启插件失败：{exc}", tone="error")
        if ok:
            self._set_action_status("插件已重启。", tone="ok")
        elif not self._action_message:
            self._set_action_status("插件未能重启，请查看诊断信息。", tone="error")
        self.refresh()
        return ok

    def _toggle_plugin(self, plugin_id: str, enabled: bool) -> bool:
        host = self.plugin_host
        self._set_action_status("")
        try:
            if enabled:
                fn = getattr(host, "enable", None)
                ok = bool(fn(plugin_id, start=not self.standalone)) if callable(fn) else False
            else:
                fn = getattr(host, "disable", None)
                ok = bool(fn(plugin_id)) if callable(fn) else False
        except Exception as exc:  # noqa: BLE001
            ok = False
            self._set_action_status(f"操作失败：{exc}")
        if not ok and not self._action_message:
            self._set_action_status("插件状态更新失败。")
        elif ok and enabled and self.standalone:
            self._set_action_status("插件已启用，关闭并重新打开「桌宠设置」后可配置插件选项与许可。")
        self.refresh()
        return ok

    def _toggle_feature(self, plugin_id: str, feature_id: str, enabled: bool) -> bool:
        host = self.plugin_host
        self._set_action_status("")
        try:
            fn = (
                getattr(host, "set_feature_enabled", None)
                or getattr(host, "enable_feature", None)
            )
            ok = bool(fn(plugin_id, feature_id, enabled)) if callable(fn) else False
            if ok and not self.standalone:
                restart = getattr(host, "restart_plugin", None)
                if callable(restart):
                    try:
                        restart(plugin_id)
                    except Exception:  # noqa: BLE001
                        log.debug("插件重启失败", exc_info=True)
        except Exception as exc:  # noqa: BLE001
            ok = False
            self._set_action_status(f"功能开关更新失败：{exc}")
        if not ok and not self._action_message:
            self._set_action_status("功能开关更新失败。")
        self.refresh()
        return ok

    def _plugin_status(self, plugin_id: str) -> dict:
        host = self.plugin_host
        getter = getattr(host, "plugin_status", None) if host is not None else None
        try:
            if callable(getter):
                doc = getter(plugin_id)
                if isinstance(doc, Mapping):
                    return dict(doc)
            status_doc = host.status() if callable(getattr(host, "status", None)) else {}
            items = status_doc.get("plugins") if isinstance(status_doc, Mapping) else None
            for item in items or []:
                if isinstance(item, Mapping) and str(item.get("id") or "") == plugin_id:
                    return dict(item)
        except Exception:  # noqa: BLE001
            log.debug("读取插件状态失败", exc_info=True)
        return {}

    def _invoke_license_action(self, plugin_id: str, key: str, *, value=None,
                               with_value: bool = False, parent=None) -> dict:
        domains = self._plugin_domains(self.plugin_host, plugin_id)
        domain = next(
            (d for d in domains if callable(getattr(d, "run_action", None))), None)
        if domain is None:
            result = {"ok": False, "message": UNSUPPORTED_ACTION_MESSAGE}
        else:
            result = call_run_action(
                domain, key, parent=parent if parent is not None else self.window(),
                value=value, with_value=with_value)
        message = str(result.get("message") or "")
        if not result.get("ok") and not message:
            message = "操作失败。"
        self._set_action_status(message)
        return result

    def _start_trial(self, plugin_id: str) -> dict:
        result = self._invoke_license_action(plugin_id, "start_trial")
        self.refresh()
        return result

    def _open_activation(self, plugin_id: str) -> bool:
        status = self._plugin_status(plugin_id)
        name = str(status.get("name") or plugin_id).strip()
        runtime = self._runtime_status(plugin_id) or {}
        license_doc = runtime.get("license") if isinstance(runtime, Mapping) else {}
        dialog_holder = {"dialog": None}
        previous_message = self._action_message

        def submit(code: str) -> dict:
            result = self._invoke_license_action(
                plugin_id, "activate_license", value=code, with_value=True,
                parent=dialog_holder["dialog"] or self.window())
            if result.get("ok"):
                self._last_activation_message = str(result.get("message") or "")
            else:
                # 失败文案只留在激活弹窗里；取消后页面状态栏不残留失败提示。
                self._set_action_status(previous_message)
            return result

        dialog = PluginActivationDialog(
            self.window(), name,
            license_doc if isinstance(license_doc, Mapping) else {}, submit)
        dialog_holder["dialog"] = dialog
        code = dialog.exec()
        dialog.deleteLater()
        if code == QDialog.DialogCode.Accepted:
            self._set_action_status(self._last_activation_message or "已激活")
            self.refresh()
            return True
        self._set_action_status(previous_message)
        return False

    def _open_settings(self, plugin_id: str):
        return self.open_plugin_settings(plugin_id)

    def open_plugin_settings(self, plugin_id: str):
        dialog = PluginSettingsDialog(
            self.dialog, self.config, self.plugin_host, plugin_id,
            standalone=self.standalone, parent=self.window())
        dialog.exec()
        uninstalled = bool(getattr(dialog, "_uninstalled", False))
        plugin_name = (
            dialog._plugin_name()
            if callable(getattr(dialog, "_plugin_name", None))
            else plugin_id
        )
        dialog.deleteLater()
        if uninstalled:
            self._set_action_status(
                f"已卸载插件「{plugin_name}」（配置与许可数据已保留）。", tone="ok")
        self.refresh()
        return dialog

    def _update_plugin(self, plugin_id: str, item: dict) -> None:
        self.open_update_source(auto_update_item=item)

    def _open_update_source(self):
        return self.open_update_source()

    def open_update_source(self, *, auto_update_item=None):
        dialog = PluginUpdatesDialog(
            self.dialog, self.config, self.plugin_host,
            manager=self._update_manager_injected,
            plugin_fetcher=self._plugin_fetcher,
            auto_update_item=auto_update_item,
            parent=self.window())
        dialog.changed.connect(self._on_update_dialog_changed)
        dialog.exec()
        dialog.deleteLater()
        self.refresh()
        return dialog

    def _on_update_dialog_changed(self) -> None:
        self.refresh()

    def _choose_zip(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self, "选择插件包", "", "插件包 (*.zip);;所有文件 (*)")
        if selected:
            self.install_package(selected, interactive_overwrite=True)

    def _choose_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "选择插件文件夹")
        if selected:
            self.install_package(selected, interactive_overwrite=True)

    def _confirm_overwrite(self, message: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("覆盖重新安装插件")
        box.setText("已安装相同版本的插件，是否覆盖重新安装？")
        box.setInformativeText(
            f"{message}\n\n覆盖安装会保留你现有的插件配置与激活许可。"
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        ok_btn = box.addButton("覆盖安装", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        try:
            box.exec()
            return box.clickedButton() is ok_btn
        finally:
            box.deleteLater()

    def install_package(self, package_path: str, *, force: bool = False,
                        interactive_overwrite: bool = False) -> bool:
        path = str(package_path or "").strip()
        if not path:
            self._set_action_status("未选择插件包。", tone="warn")
            return False
        try:
            from . import updater
            result = updater.install_plugin_package(
                path,
                plugins_dir=getattr(self.plugin_host, "plugins_dir", None),
                config=self.config,
                core_version=CORE_VERSION,
                public_key=PLUGIN_TRUSTED_PUBLIC_KEY,
                require_signature=True,
                allow_new=True,
                require_enabled=False,
                force=force,
            )
            if (
                interactive_overwrite
                and not force
                and isinstance(result, Mapping)
                and str(result.get("status") or "") == "up_to_date"
            ):
                if self._confirm_overwrite(str(result.get("message") or "")):
                    result = updater.install_plugin_package(
                        path,
                        plugins_dir=getattr(self.plugin_host, "plugins_dir", None),
                        config=self.config,
                        core_version=CORE_VERSION,
                        public_key=PLUGIN_TRUSTED_PUBLIC_KEY,
                        require_signature=True,
                        allow_new=True,
                        require_enabled=False,
                        force=True,
                    )
        except Exception as exc:  # noqa: BLE001
            self._set_action_status(f"安装失败：{exc}", tone="error")
            return False
        plugin_id = str((result or {}).get("plugin_id") or "").strip()
        message = str((result or {}).get("message") or "插件包已安装。")
        host = self.plugin_host
        if host is not None and plugin_id:
            if not self.standalone and callable(getattr(host, "is_enabled", None)):
                try:
                    if host.is_enabled(plugin_id):
                        reload_fn = getattr(host, "reload", None)
                        if callable(reload_fn):
                            reload_fn()
                            message += "（已自动热重载）"
                    elif (result or {}).get("status") == "installed":
                        message += "。打开右侧开关启用后，点「设置」即可配置。"
                except Exception:  # noqa: BLE001
                    log.debug("安装插件后刷新宿主失败", exc_info=True)
            elif (result or {}).get("status") == "installed":
                message += "。打开右侧开关启用后，重新打开设置即可配置。"
        self._set_action_status(message, tone="ok")
        self.refresh()
        return True

    def shutdown(self) -> None:
        self._timer.stop()
        if self._owned_host is None:
            return
        stop_all = getattr(self._owned_host, "stop_all", None)
        if callable(stop_all):
            try:
                stop_all()
            except Exception:  # noqa: BLE001
                pass


def build_domain(dialog, config, *, plugin_host=None, standalone: bool = False,
                 on_changed=None, update_manager=None, plugin_fetcher=None) -> PluginsDomain:
    host = plugin_host
    owned = None
    if host is None:
        from .plugin_host import PluginHost, default_plugins_dir, default_state_path

        config_dir = getattr(config, "dir", None) if config is not None else None
        plugins_dir = default_plugins_dir()
        state_path = default_state_path(config_dir)
        host = PluginHost(
            plugins_dir=plugins_dir,
            state_path=state_path,
            data_dir=state_path.parent / "plugin-data",
            core_version=CORE_VERSION,
            public_key=PLUGIN_TRUSTED_PUBLIC_KEY,
        )
        try:
            host.discover()
        except Exception:  # noqa: BLE001
            log.debug("插件宿主初始化失败", exc_info=True)
        owned = host
    return PluginsDomain(
        dialog, config, host, standalone=standalone,
        on_changed=on_changed, owned_host=owned,
        update_manager=update_manager, plugin_fetcher=plugin_fetcher)
