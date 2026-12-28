"""Страница «Интернет»: встроенные TgWsProxy и zapret с переключателями и статусами."""
from __future__ import annotations

import threading
import time
from typing import Any

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIntValidator
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.logger import get_logger
from core.tgwsproxy import DEFAULT_PORT as PROXY_DEFAULT_PORT
from core.tgwsproxy import TgWsProxyController, core_version, normalize_config
from core.zapret import (
    DEFAULT_STRATEGY,
    PACKAGE_VERSION as ZAPRET_VERSION,
    ZapretController,
)
from ui.theme_manager import init_fonts
from ui.widgets import Pill, ToggleSwitch, hline

log = get_logger("internet")

DEFAULT_RECHECK_DAYS = 7


def _mono_font(pixel_size: int = 12) -> QFont:
    fonts = init_fonts()
    font = QFont(fonts.get("mono") or "Consolas")
    font.setPixelSize(pixel_size)
    return font


class InternetPage(QWidget):
    notify = Signal(str, str, int)
    state_changed = Signal()
    _proxy_done = Signal(str, bool, str)
    _zapret_done = Signal(str, bool, str)
    _test_progress = Signal(object)
    _test_done = Signal(object)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._zapret = ZapretController()
        self._proxy = TgWsProxyController()
        self._proxy_busy = False
        self._zapret_busy = False
        self._lists_busy = False
        self._startup_applied = False
        self._closed = False
        self._test_reason = ""
        self._test_quiet = False
        self._test_in_flight = False
        self._auto_test_started = False
        self._proxy_cfg: dict[str, Any] = {}
        self._zapret_available = False
        self._last_tool_state: tuple[Any, ...] | None = None

        self._build_ui()
        self._proxy_done.connect(self._on_proxy_done)
        self._zapret_done.connect(self._on_zapret_done)
        self._test_progress.connect(self._on_test_progress)
        self._test_done.connect(self._on_test_done)

        self._load_settings()
        self._zapret_available = self._zapret.available()
        if not self._zapret_available:
            self._zapret_status.setText(
                tr("Компоненты zapret не найдены (native/zapret). Переустановите Slotar.")
            )
            self._zapret_status.setVisible(True)
            self._zapret_switch.setEnabled(False)
            self._test_btn.setEnabled(False)
            self._lists_btn.setEnabled(False)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1000)
        self._poll_timer.timeout.connect(self._refresh_states)
        self._poll_timer.start()
        self._refresh_proxy_link()
        self._refresh_cache_info()
        self._refresh_states()

    # ==================================================================
    # Построение интерфейса
    # ==================================================================
    @staticmethod
    def _make_card(parent: QWidget) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("Card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 15, 18, 18)
        box.setSpacing(12)
        return card, box

    @staticmethod
    def _switch_row(parent: QWidget, title: str, description: str, switch: ToggleSwitch) -> QWidget:
        row = QWidget(parent)
        row.setObjectName("Transparent")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(14)
        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        title_label = QLabel(tr(title), row)
        title_label.setStyleSheet("font-weight: 600;")
        title_label.setWordWrap(True)
        text_col.addWidget(title_label)
        if description:
            desc_label = QLabel(tr(description), row)
            desc_label.setObjectName("Small")
            desc_label.setWordWrap(True)
            text_col.addWidget(desc_label)
        layout.addLayout(text_col, 1)
        switch.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(switch, 0, Qt.AlignVCenter)
        return row

    def _card_header(
        self,
        box: QVBoxLayout,
        card: QWidget,
        title: str,
        version_line: str,
        description: str,
    ) -> tuple[Pill, ToggleSwitch]:
        header = QHBoxLayout()
        header.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_label = QLabel(tr(title), card)
        title_label.setStyleSheet("font-size: 16px; font-weight: 700;")
        title_row.addWidget(title_label)
        ver_label = QLabel(version_line, card)
        ver_label.setObjectName("Small")
        ver_label.setFont(_mono_font(11))
        title_row.addWidget(ver_label)
        title_row.addStretch(1)
        title_col.addLayout(title_row)
        desc_label = QLabel(tr(description), card)
        desc_label.setObjectName("Small")
        desc_label.setWordWrap(True)
        title_col.addWidget(desc_label)
        header.addLayout(title_col, 1)

        right = QHBoxLayout()
        right.setSpacing(10)
        pill = Pill(tr("Выключен"), "off", card)
        switch = ToggleSwitch(card)
        right.addWidget(pill, 0, Qt.AlignVCenter)
        right.addWidget(switch, 0, Qt.AlignVCenter)
        header.addLayout(right, 0)
        box.addLayout(header)
        box.addWidget(hline(card))
        return pill, switch

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)

        host = QWidget()
        host.setObjectName("PageBody")
        scroll.setWidget(host)
        host_row = QHBoxLayout(host)
        host_row.setContentsMargins(26, 20, 26, 28)
        host_row.setSpacing(0)
        content = QWidget(host)
        content.setObjectName("Transparent")
        content.setMaximumWidth(980)
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        host_row.addWidget(content, 1, Qt.AlignHCenter)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel(tr("Интернет"), content)
        title.setObjectName("H1")
        subtitle = QLabel(
            tr(
                "Встроенные сетевые инструменты Slotar. Работают внутри приложения: без отдельных окон, "
                "трея и проверок обновлений."
            ),
            content,
        )
        subtitle.setObjectName("Small")
        subtitle.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        layout.addLayout(title_col)

        layout.addWidget(self._build_proxy_card(content))
        layout.addWidget(self._build_zapret_card(content))
        layout.addStretch(1)

    def _build_proxy_card(self, parent: QWidget) -> QFrame:
        card, box = self._make_card(parent)
        proxy_version = core_version() or "1.12.0"
        self._proxy_pill, self._proxy_switch = self._card_header(
            box,
            card,
            "TgWsProxy",
            f"v{proxy_version} · MIT · Flowseal",
            "Локальный MTProto-прокси для Telegram Desktop: трафик идёт через WebSocket/Cloudflare "
            "на серверы Telegram. Слушает только 127.0.0.1.",
        )
        self._proxy_switch.toggled.connect(self._on_proxy_toggled)

        self._proxy_status = QLabel("", card)
        self._proxy_status.setObjectName("Small")
        self._proxy_status.setWordWrap(True)
        self._proxy_status.setVisible(False)
        self._proxy_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self._proxy_status)

        link_label = QLabel(tr("Ссылка для Telegram"), card)
        link_label.setObjectName("Small")
        box.addWidget(link_label)
        link_row = QHBoxLayout()
        link_row.setSpacing(8)
        self._proxy_link_edit = QLineEdit(card)
        self._proxy_link_edit.setObjectName("PathEdit")
        self._proxy_link_edit.setReadOnly(True)
        self._proxy_link_edit.setFont(_mono_font(12))
        self._proxy_link_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        link_row.addWidget(self._proxy_link_edit, 1)
        self._connect_btn = QPushButton(tr("Подключить Telegram"), card)
        self._connect_btn.setObjectName("Primary")
        self._connect_btn.setCursor(Qt.PointingHandCursor)
        self._connect_btn.setToolTip(tr("Открыть Telegram и добавить прокси Slotar"))
        self._connect_btn.clicked.connect(self._on_connect_telegram)
        link_row.addWidget(self._connect_btn, 0)
        self._copy_link_btn = QPushButton(tr("Скопировать"), card)
        self._copy_link_btn.setObjectName("Secondary")
        self._copy_link_btn.setCursor(Qt.PointingHandCursor)
        self._copy_link_btn.clicked.connect(self._on_copy_link)
        link_row.addWidget(self._copy_link_btn, 0)
        box.addLayout(link_row)

        params_row = QHBoxLayout()
        params_row.setSpacing(12)
        port_col = QVBoxLayout()
        port_col.setSpacing(4)
        port_label = QLabel(tr("Порт"), card)
        port_label.setObjectName("Small")
        port_col.addWidget(port_label)
        self._proxy_port_edit = QLineEdit(card)
        self._proxy_port_edit.setFixedWidth(96)
        self._proxy_port_edit.setValidator(QIntValidator(1, 65535, self._proxy_port_edit))
        self._proxy_port_edit.setAlignment(Qt.AlignCenter)
        self._proxy_port_edit.editingFinished.connect(self._on_proxy_port_changed)
        port_col.addWidget(self._proxy_port_edit)
        params_row.addLayout(port_col, 0)

        secret_col = QVBoxLayout()
        secret_col.setSpacing(4)
        secret_label = QLabel(tr("Секрет (32 hex)"), card)
        secret_label.setObjectName("Small")
        secret_col.addWidget(secret_label)
        self._proxy_secret_edit = QLineEdit(card)
        self._proxy_secret_edit.setObjectName("PathEdit")
        self._proxy_secret_edit.setFont(_mono_font(12))
        self._proxy_secret_edit.setReadOnly(True)
        self._proxy_secret_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        secret_col.addWidget(self._proxy_secret_edit)
        params_row.addLayout(secret_col, 1)
        box.addLayout(params_row)

        self._proxy_autostart_switch = ToggleSwitch(card)
        self._proxy_autostart_switch.toggled.connect(self._on_proxy_autostart_toggled)
        box.addWidget(
            self._switch_row(
                card,
                "Запускать вместе со Slotar",
                "Прокси поднимается при старте Slotar и выключается при полном выходе из приложения.",
                self._proxy_autostart_switch,
            )
        )
        return card

    def _build_zapret_card(self, parent: QWidget) -> QFrame:
        card, box = self._make_card(parent)
        self._zapret_pill, self._zapret_switch = self._card_header(
            box,
            card,
            "zapret",
            f"{ZAPRET_VERSION} · Flowseal / bol-van",
            "Обход DPI для Discord, YouTube и других сервисов. winws.exe запускается напрямую, "
            "без bat-окон, обновления Flowseal и всплывающие окна отключены.",
        )
        self._zapret_switch.toggled.connect(self._on_zapret_toggled)

        self._zapret_status = QLabel("", card)
        self._zapret_status.setObjectName("Small")
        self._zapret_status.setWordWrap(True)
        self._zapret_status.setVisible(False)
        self._zapret_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self._zapret_status)

        self._zapret_strategy_label = QLabel("", card)
        self._zapret_strategy_label.setStyleSheet("font-weight: 600;")
        self._zapret_strategy_label.setWordWrap(True)
        box.addWidget(self._zapret_strategy_label)

        self._zapret_details = QLabel("", card)
        self._zapret_details.setObjectName("Small")
        self._zapret_details.setWordWrap(True)
        box.addWidget(self._zapret_details)

        self._zapret_progress = QProgressBar(card)
        self._zapret_progress.setTextVisible(False)
        self._zapret_progress.setFixedHeight(8)
        self._zapret_progress.setVisible(False)
        box.addWidget(self._zapret_progress)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._test_btn = QPushButton(tr("Проверить стратегии"), card)
        self._test_btn.setObjectName("Secondary")
        self._test_btn.setCursor(Qt.PointingHandCursor)
        self._test_btn.setToolTip(
            tr("Перебрать все general*.bat, проверить доступность Discord, YouTube и других целей и выбрать лучшую")
        )
        self._test_btn.clicked.connect(self._on_test_clicked)
        buttons.addWidget(self._test_btn, 0)
        self._lists_btn = QPushButton(tr("Обновить списки"), card)
        self._lists_btn.setObjectName("Secondary")
        self._lists_btn.setCursor(Qt.PointingHandCursor)
        self._lists_btn.setToolTip(tr("Скачать актуальный список адресов ipset-all.txt (без правки системного hosts)"))
        self._lists_btn.clicked.connect(self._on_lists_clicked)
        buttons.addWidget(self._lists_btn, 0)
        buttons.addStretch(1)
        box.addLayout(buttons)

        test_note = QLabel(
            tr(
                "Проверка перебирает все стратегии и занимает 1–3 минуты: на это время обход выключается. "
                "Проверку можно отменить той же кнопкой."
            ),
            card,
        )
        test_note.setObjectName("Small")
        test_note.setWordWrap(True)
        box.addWidget(test_note)

        self._zapret_autostart_switch = ToggleSwitch(card)
        self._zapret_autostart_switch.toggled.connect(self._on_zapret_autostart_toggled)
        box.addWidget(
            self._switch_row(
                card,
                "Запускать вместе со Slotar",
                "При старте Slotar сразу поднимается лучшая сохранённая стратегия; при выходе из Slotar обход выключается.",
                self._zapret_autostart_switch,
            )
        )

        recheck_row = QWidget(card)
        recheck_row.setObjectName("Transparent")
        recheck_layout = QHBoxLayout(recheck_row)
        recheck_layout.setContentsMargins(0, 2, 0, 2)
        recheck_layout.setSpacing(14)
        recheck_text = QVBoxLayout()
        recheck_text.setSpacing(1)
        recheck_title = QLabel(tr("Перепроверять стратегии автоматически"), recheck_row)
        recheck_title.setStyleSheet("font-weight: 600;")
        recheck_title.setWordWrap(True)
        recheck_text.addWidget(recheck_title)
        recheck_desc = QLabel(
            tr(
                "При запуске Slotar, если прошло больше указанного числа дней, в фоне проверяются все стратегии "
                "и выбирается новая лучшая. 0 — только по кнопке."
            ),
            recheck_row,
        )
        recheck_desc.setObjectName("Small")
        recheck_desc.setWordWrap(True)
        recheck_text.addWidget(recheck_desc)
        recheck_layout.addLayout(recheck_text, 1)
        self._recheck_spin = QSpinBox(recheck_row)
        self._recheck_spin.setRange(0, 365)
        self._recheck_spin.setSuffix(tr(" дн."))
        self._recheck_spin.setFixedWidth(96)
        self._recheck_spin.setToolTip(tr("0 — не проверять автоматически, только по кнопке"))
        self._recheck_spin.valueChanged.connect(self._on_recheck_days_changed)
        recheck_layout.addWidget(self._recheck_spin, 0, Qt.AlignVCenter)
        box.addWidget(recheck_row)
        return card

    # ==================================================================
    # Настройки
    # ==================================================================
    def _internet_settings(self) -> dict[str, Any]:
        raw = self.config.settings().get("internet")
        return dict(raw) if isinstance(raw, dict) else {}

    def _save_internet(self, data: dict[str, Any]) -> None:
        self.config.set_setting("internet", dict(data))

    def _ensure_proxy_config(self) -> dict[str, Any]:
        data = self._internet_settings()
        raw = data.get("tgwsproxy")
        raw_cfg = dict(raw) if isinstance(raw, dict) else {}
        normalized = normalize_config(raw_cfg)
        if raw_cfg != normalized:
            data["tgwsproxy"] = normalized
            self._save_internet(data)
        self._proxy.configure(normalized)
        self._proxy_cfg = normalized
        return normalized

    def _update_proxy_settings(self, **changes: Any) -> dict[str, Any]:
        data = self._internet_settings()
        raw = data.get("tgwsproxy")
        raw_cfg = dict(raw) if isinstance(raw, dict) else {}
        raw_cfg.update(changes)
        normalized = normalize_config(raw_cfg)
        data["tgwsproxy"] = normalized
        self._save_internet(data)
        self._proxy.configure(normalized)
        self._proxy_cfg = normalized
        return normalized

    def _load_settings(self) -> None:
        cfg = self._ensure_proxy_config()
        settings = self._internet_settings()

        for widget, value in (
            (self._proxy_autostart_switch, bool(settings.get("tgwsproxy_autostart", False))),
            (self._zapret_autostart_switch, bool(settings.get("zapret_autostart", True))),
        ):
            widget.set_checked_silent(value)

        self._proxy_port_edit.setText(str(cfg["port"]))
        self._proxy_secret_edit.setText(str(cfg["secret"]))
        days = self._recheck_days()
        self._recheck_spin.blockSignals(True)
        self._recheck_spin.setValue(days)
        self._recheck_spin.blockSignals(False)

    def _recheck_days(self) -> int:
        try:
            days = int(self._internet_settings().get("zapret_recheck_days", DEFAULT_RECHECK_DAYS))
        except (TypeError, ValueError):
            days = DEFAULT_RECHECK_DAYS
        return max(0, min(365, days))

    def reload_from_config(self) -> None:
        self._load_settings()
        self._refresh_proxy_link()
        self._refresh_cache_info()
        self._refresh_states()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        # Цвета задаёт общий QSS темы; дочерние ToggleSwitch/Pill получают тему
        # через apply_theme_tree, здесь дополнительных цветов нет.
        return

    def _notify(self, text: str, kind: str = "info", timeout_ms: int = 3200) -> None:
        self.notify.emit(str(text), str(kind), int(timeout_ms))

    def tool_status(self) -> dict[str, dict[str, Any]]:
        """Краткое состояние инструментов для кнопок на главном экране."""
        testing = self._is_testing()
        zapret_running = self._zapret.is_running()
        proxy_running = self._proxy.is_running()
        if testing:
            zapret_busy_label = tr("Проверка…")
        elif self._lists_busy:
            zapret_busy_label = tr("Обновление…")
        elif zapret_running:
            zapret_busy_label = tr("Остановка…")
        else:
            zapret_busy_label = tr("Запуск…")
        return {
            "zapret": {
                "running": bool(zapret_running) and not testing,
                "busy": bool(self._zapret_busy or self._lists_busy or testing),
                "available": bool(
                    self._zapret_available and not self._closed and not testing and not self._lists_busy
                ),
                "busy_label": zapret_busy_label,
            },
            "proxy": {
                "running": bool(proxy_running),
                "busy": bool(self._proxy_busy),
                "available": bool(not self._closed),
                "busy_label": tr("Остановка…") if proxy_running else tr("Запуск…"),
            },
        }

    def toggle_tool(self, tool: str) -> None:
        """Включить/выключить zapret или TgWsProxy по нажатию на главном экране."""
        key = str(tool or "").strip().lower()
        if key == "zapret":
            if self._closed or self._zapret_busy or self._lists_busy or self._is_testing():
                self._refresh_states()
                return
            if self._zapret.is_running():
                self._stop_zapret(quiet=False)
            else:
                self._start_zapret(quiet=False)
        elif key == "proxy":
            if self._closed or self._proxy_busy:
                self._refresh_states()
                return
            if self._proxy.is_running():
                self._stop_proxy(quiet=False)
            else:
                self._start_proxy(quiet=False)
        self._emit_tool_state()

    def _emit_tool_state(self) -> None:
        status = self.tool_status()
        signature = tuple(
            (name, item["running"], item["busy"], item["available"], item["busy_label"])
            for name, item in status.items()
        )
        if signature == self._last_tool_state:
            return
        self._last_tool_state = signature
        self.state_changed.emit()

    # ==================================================================
    # TgWsProxy: действия
    # ==================================================================
    def _refresh_proxy_link(self) -> None:
        cfg = self._proxy_cfg or self._ensure_proxy_config()
        self._proxy_link_edit.setText(self._proxy.link(cfg))
        self._proxy_secret_edit.setText(str(cfg.get("secret") or ""))
        self._proxy_port_edit.setText(str(cfg.get("port") or PROXY_DEFAULT_PORT))

    def _set_proxy_status(self, message: str) -> None:
        self._proxy_status.setText(message)
        self._proxy_status.setVisible(bool(message))

    def _copy_text(self, text: str) -> bool:
        try:
            QApplication.clipboard().setText(text)
            return True
        except Exception:
            return False

    def _on_copy_link(self) -> None:
        link = self._proxy.link(self._proxy_cfg)
        if self._copy_text(link):
            self._notify("Ссылка для Telegram скопирована", "success")
        else:
            self._notify("Не удалось скопировать ссылку", "error")

    def _on_connect_telegram(self) -> None:
        if not self._proxy.is_running():
            self._notify("Сначала включите TgWsProxy", "warning")
            return
        link = self._proxy.link(self._proxy_cfg)
        self._copy_text(link)
        opened = False
        try:
            opened = bool(QDesktopServices.openUrl(QUrl(link)))
        except Exception:
            opened = False
        if opened:
            self._notify("Открываю Telegram… Ссылка также скопирована в буфер", "info", 4200)
        else:
            self._notify("Ссылка скопирована — вставьте её в Telegram", "success", 4200)

    def _on_proxy_toggled(self, checked: bool) -> None:
        if self._closed or self._proxy_busy:
            self._proxy_switch.set_checked_silent(self._proxy.is_running() and not self._proxy_busy)
            return
        if checked:
            if self._proxy.is_running():
                self._refresh_states()
                return
            self._start_proxy(quiet=False)
        else:
            self._stop_proxy(quiet=False)

    def _start_proxy(self, *, quiet: bool = False, action: str | None = None) -> None:
        if self._closed or self._proxy_busy or self._proxy.is_running():
            return
        self._proxy_busy = True
        self._proxy_switch.setEnabled(False)
        self._proxy_pill.setText(tr("Запуск…"))
        self._proxy_pill.set_tone("busy")
        self._set_proxy_status("")
        self._emit_tool_state()
        cfg = dict(self._proxy_cfg)
        act = action or ("auto-start" if quiet else "start")

        def worker() -> None:
            ok, message = self._proxy.start(cfg)
            self._proxy_done.emit(act, bool(ok), str(message))

        threading.Thread(target=worker, name="slotar-tgwsproxy-start", daemon=True).start()

    def _stop_proxy(self, *, quiet: bool = False, action: str | None = None) -> None:
        if self._closed and not self._proxy.is_running():
            return
        if self._proxy_busy:
            return
        if not self._proxy.is_running() and not self._proxy_busy:
            self._refresh_states()
            return
        self._proxy_busy = True
        self._proxy_switch.setEnabled(False)
        self._proxy_pill.setText(tr("Остановка…"))
        self._proxy_pill.set_tone("busy")
        self._emit_tool_state()
        act = action or ("auto-stop" if quiet else "stop")

        def worker() -> None:
            try:
                self._proxy.stop()
                self._proxy_done.emit(act, True, "")
            except Exception as exc:  # pragma: no cover - защита от неожиданных ошибок потока
                log.exception("Ошибка остановки TgWsProxy")
                self._proxy_done.emit(act, False, str(exc))

        threading.Thread(target=worker, name="slotar-tgwsproxy-stop", daemon=True).start()

    def _on_proxy_done(self, action: str, ok: bool, message: str) -> None:
        if self._closed:
            return
        self._proxy_busy = False
        quiet = action.startswith("auto-")
        user_action = action in ("start", "stop", "restart", "apply")
        if action in ("stop", "auto-stop"):
            if not ok:
                self._set_proxy_status(message)
                self._notify(f"Не удалось остановить TgWsProxy: {message}", "error", 5200)
            self._refresh_states()
            return
        if ok:
            log.info("TgWsProxy: %s", message)
            self._set_proxy_status("")
            if action == "apply":
                self._notify("Порт изменён — TgWsProxy перезапущен", "success")
            elif user_action:
                self._notify(message, "success")
        else:
            log.warning("TgWsProxy не запущен: %s", message)
            self._set_proxy_status(message)
            if not quiet or action in ("start", "restart", "apply", "auto-start"):
                self._notify(message, "error", 5600)
        self._refresh_states()

    def _on_proxy_port_changed(self) -> None:
        text = self._proxy_port_edit.text().strip()
        try:
            port = int(text)
        except ValueError:
            port = -1
        if port < 1 or port > 65535:
            self._proxy_port_edit.setText(str(self._proxy_cfg.get("port") or PROXY_DEFAULT_PORT))
            return
        if port == int(self._proxy_cfg.get("port") or PROXY_DEFAULT_PORT):
            return
        if self._proxy_busy:
            # Запуск/остановка уже идёт — не меняем порт на ходу.
            self._proxy_port_edit.setText(str(self._proxy_cfg.get("port") or PROXY_DEFAULT_PORT))
            return
        was_running = self._proxy.is_running()
        self._update_proxy_settings(port=port)
        self._refresh_proxy_link()
        if was_running and not self._closed:
            self._restart_proxy()

    def _restart_proxy(self) -> None:
        if self._closed or self._proxy_busy:
            return
        self._proxy_busy = True
        self._proxy_switch.setEnabled(False)
        self._proxy_pill.setText(tr("Перезапуск…"))
        self._proxy_pill.set_tone("busy")
        self._set_proxy_status("")
        self._emit_tool_state()
        cfg = dict(self._proxy_cfg)

        def worker() -> None:
            self._proxy.stop()
            ok, message = self._proxy.start(cfg)
            self._proxy_done.emit("apply", bool(ok), str(message))

        threading.Thread(target=worker, name="slotar-tgwsproxy-restart", daemon=True).start()

    def _on_proxy_autostart_toggled(self, checked: bool) -> None:
        if not hasattr(self, "_proxy_autostart_switch"):
            return
        data = self._internet_settings()
        data["tgwsproxy_autostart"] = bool(checked)
        self._save_internet(data)

    # ==================================================================
    # zapret: действия
    # ==================================================================
    def _set_zapret_status(self, message: str) -> None:
        self._zapret_status.setText(message)
        self._zapret_status.setVisible(bool(message))

    def _on_zapret_toggled(self, checked: bool) -> None:
        if self._closed or self._zapret_busy or self._lists_busy or self._is_testing():
            actual = (
                self._zapret.is_running()
                and not self._is_testing()
                and not self._zapret_busy
                and not self._lists_busy
            )
            self._zapret_switch.set_checked_silent(actual)
            return
        if checked:
            if self._zapret.is_running():
                self._refresh_states()
                return
            self._start_zapret(quiet=False)
        else:
            self._stop_zapret(quiet=False)

    def _start_zapret(self, *, quiet: bool = False, strategy: str | None = None) -> None:
        if self._closed or self._zapret_busy or self._lists_busy or self._is_testing():
            return
        if not self._zapret.available():
            message = "Компоненты zapret не найдены (native/zapret)"
            self._set_zapret_status(message)
            if not quiet:
                self._notify(message, "error", 5200)
            self._refresh_states()
            return
        self._zapret_busy = True
        self._zapret_switch.setEnabled(False)
        self._zapret_pill.setText(tr("Запуск…"))
        self._zapret_pill.set_tone("busy")
        self._set_zapret_status("")
        self._emit_tool_state()
        act = "auto-start" if quiet else "start"

        def worker() -> None:
            ok, message = self._zapret.start(strategy)
            self._zapret_done.emit(act, bool(ok), str(message))

        threading.Thread(target=worker, name="slotar-zapret-start", daemon=True).start()

    def _stop_zapret(self, *, quiet: bool = False, action: str | None = None) -> None:
        if self._lists_busy:
            return
        if self._zapret_busy and not self._zapret.is_testing():
            return
        self._zapret_busy = True
        self._zapret_switch.setEnabled(False)
        if not self._zapret.is_testing():
            self._zapret_pill.setText(tr("Остановка…"))
            self._zapret_pill.set_tone("busy")
        self._emit_tool_state()
        act = action or ("auto-stop" if quiet else "stop")

        def worker() -> None:
            try:
                self._zapret.stop()
                self._zapret_done.emit(act, True, "")
            except Exception as exc:  # pragma: no cover
                log.exception("Ошибка остановки zapret")
                self._zapret_done.emit(act, False, str(exc))

        threading.Thread(target=worker, name="slotar-zapret-stop", daemon=True).start()

    def _on_zapret_done(self, action: str, ok: bool, message: str) -> None:
        if self._closed:
            return
        if action == "lists":
            self._lists_busy = False
            self._lists_btn.setText(tr("Обновить списки"))
            self._lists_btn.setEnabled(self._zapret_available and not self._is_testing())
            if ok:
                log.info(message)
                self._notify(message, "success", 4600)
            else:
                log.warning("Обновление списков zapret: %s", message)
                self._notify(message, "error", 5600)
            self._refresh_states()
            return
        self._zapret_busy = False
        quiet = action.startswith("auto-")
        if action in ("stop", "auto-stop"):
            if not ok:
                self._set_zapret_status(message)
                self._notify(f"Не удалось выключить zapret: {message}", "error", 5200)
            self._refresh_states()
            return
        if ok:
            log.info("zapret: %s", message)
            self._set_zapret_status("")
            self._refresh_cache_info()
            if not quiet:
                self._notify(message, "success")
        else:
            log.warning("zapret не запущен: %s", message)
            self._set_zapret_status(message)
            if not quiet or action == "auto-start":
                self._notify(message, "error", 5600)
        self._refresh_states()
        if ok and action == "auto-start":
            self._schedule_auto_recheck()

    def _on_zapret_autostart_toggled(self, checked: bool) -> None:
        if not hasattr(self, "_zapret_autostart_switch"):
            return
        data = self._internet_settings()
        data["zapret_autostart"] = bool(checked)
        self._save_internet(data)

    def _on_recheck_days_changed(self, value: int) -> None:
        if not hasattr(self, "_recheck_spin"):
            return
        data = self._internet_settings()
        data["zapret_recheck_days"] = max(0, min(365, int(value)))
        self._save_internet(data)

    def _on_lists_clicked(self) -> None:
        if self._closed or self._lists_busy or self._zapret_busy or self._is_testing():
            return
        if not self._zapret_available:
            self._notify("Компоненты zapret не найдены (native/zapret)", "error", 5200)
            return
        self._lists_busy = True
        self._lists_btn.setEnabled(False)
        self._lists_btn.setText(tr("Обновление…"))
        self._zapret_switch.setEnabled(False)
        self._test_btn.setEnabled(False)
        self._zapret_pill.setText(tr("Обновление…"))
        self._zapret_pill.set_tone("busy")

        def worker() -> None:
            ok, message = self._zapret.update_lists()
            self._zapret_done.emit("lists", bool(ok), str(message))

        threading.Thread(target=worker, name="slotar-zapret-lists", daemon=True).start()

    # ---------- проверка стратегий ----------
    def _is_testing(self) -> bool:
        """Проверка идёт или уже завершает перезапуск zapret (до прихода _test_done)."""
        return self._test_in_flight or self._zapret.is_testing()

    def _on_test_clicked(self) -> None:
        if self._closed or self._zapret_busy or self._lists_busy:
            return
        if self._is_testing():
            if self._zapret.is_testing():
                self._zapret.cancel_test()
                self._test_btn.setEnabled(False)
                self._test_btn.setText(tr("Отмена…"))
            return
        self._begin_test(reason="manual", quiet=False)

    def _begin_test(self, *, reason: str = "manual", quiet: bool = False) -> bool:
        if self._closed or self._lists_busy or self._is_testing():
            return False
        if not self._zapret_available:
            message = "Компоненты zapret не найдены (native/zapret)"
            self._set_zapret_status(message)
            if not quiet:
                self._notify(message, "error", 5200)
            return False
        restart_after = self._zapret.is_running()
        progress_cb = lambda payload: self._test_progress.emit(dict(payload))  # noqa: E731
        done_cb = lambda result: self._test_done.emit(dict(result))  # noqa: E731
        ok, message = self._zapret.start_test(
            restart_after=restart_after,
            reason=reason,
            progress_cb=progress_cb,
            done_cb=done_cb,
        )
        if not ok:
            log.warning("Проверка стратегий zapret не запущена: %s", message)
            self._set_zapret_status(message)
            if not quiet:
                self._notify(message, "error", 5600)
            self._refresh_states()
            return False
        self._test_in_flight = True
        self._test_reason = reason
        self._test_quiet = quiet
        self._zapret_switch.setEnabled(False)
        self._zapret_switch.set_checked_silent(False)
        self._zapret_pill.setText(tr("Проверка…"))
        self._zapret_pill.set_tone("busy")
        self._set_zapret_status(tr("Идёт проверка стратегий: обход временно выключен."))
        total = max(1, len(self._zapret.strategies()))
        self._zapret_progress.setRange(0, total)
        self._zapret_progress.setValue(0)
        self._zapret_progress.setVisible(True)
        self._test_btn.setText(tr("Отменить проверку"))
        self._test_btn.setEnabled(True)
        self._lists_btn.setEnabled(False)
        self._zapret_strategy_label.setText(tr("Стратегия: проверка…"))
        if not quiet:
            self._notify("Проверка стратегий запущена — это займёт 1–3 минуты", "info", 4200)
        return True

    def _on_test_progress(self, payload: Any) -> None:
        if self._closed:
            return
        data = dict(payload or {})
        done = int(data.get("done") or 0)
        total = int(data.get("total") or 0)
        current = str(data.get("current") or "")
        best = str(data.get("best") or "")
        if total > 0:
            self._zapret_progress.setRange(0, total)
            self._zapret_progress.setValue(min(done, total))
        if total <= 0:
            return
        if done >= total and not current:
            text = f"Проверка завершена: {done} из {total}"
        else:
            text = f"Проверка стратегий: {done} из {total}"
            if current:
                text += f" · {current}"
        if best:
            text += f" · лучшая: {best}"
        self._set_zapret_status(text)

    def _on_test_done(self, result: Any) -> None:
        self._test_in_flight = False
        self._zapret_progress.setVisible(False)
        reason = str(result.get("reason") or self._test_reason or "manual")
        quiet = bool(self._test_quiet)
        if self._closed:
            self._test_reason = ""
            self._test_quiet = False
            return
        self._test_reason = ""
        self._test_quiet = False
        self._refresh_cache_info()

        cancelled = bool(result.get("cancelled"))
        best = str(result.get("best") or "")
        previous = str(result.get("previous") or "")
        error = str(result.get("error") or "")
        restarted = bool(result.get("restarted"))
        message = str(result.get("message") or "")
        auto = reason == "auto"
        restart_failed = bool(message) and not restarted and not cancelled and not error

        if error:
            self._set_zapret_status(f"Ошибка проверки: {error}")
            if not quiet:
                self._notify(f"Ошибка проверки стратегий: {error}", "error", 5600)
            log.error("Проверка стратегий zapret завершилась ошибкой: %s", error)
        elif cancelled:
            self._set_zapret_status("Проверка стратегий отменена.")
            if not quiet:
                self._notify("Проверка стратегий отменена", "info")
            log.info("Проверка стратегий zapret отменена пользователем")
        elif restart_failed:
            self._set_zapret_status(f"Не удалось перезапустить zapret после проверки: {message}")
            self._notify(f"Не удалось перезапустить zapret после проверки: {message}", "error", 5600)
            log.warning("Проверка zapret: не удалось перезапустить zapret: %s", message)
        elif best and best != previous and auto:
            self._set_zapret_status("")
            suffix = "; zapret перезапущен" if restarted else ""
            self._notify(f"Найдена новая лучшая стратегия: {best}{suffix}", "success", 5200)
            log.info("Автопроверка zapret: новая лучшая стратегия %s (была %s)", best, previous or "-")
        elif best:
            self._set_zapret_status("")
            if not quiet:
                suffix = "; zapret перезапущен" if restarted else ""
                self._notify(f"Лучшая стратегия: {best}{suffix}", "success", 5200)
            log.info("Проверка zapret: лучшая %s (была %s), перезапуск=%s", best, previous or "-", restarted)
        else:
            message_text = "Ни одна стратегия не прошла проверку — оставлена прежняя"
            if message:
                message_text += f" ({message})"
            self._set_zapret_status(message_text)
            if not quiet:
                self._notify(message_text, "warning", 5600)
            log.warning("Проверка zapret: %s", message_text)
        self._refresh_states()

    # ---------- автозапуск и автопроверка ----------
    def apply_autostart(self) -> None:
        """Вызывается при старте Slotar: поднимает включённые инструменты."""
        if self._startup_applied or self._closed:
            return
        self._startup_applied = True
        settings = self._internet_settings()
        if bool(settings.get("zapret_autostart", True)):
            log.info("Автозапуск internet: zapret")
            self._start_zapret(quiet=True)
        if bool(settings.get("tgwsproxy_autostart", False)):
            log.info("Автозапуск internet: TgWsProxy")
            self._start_proxy(quiet=True)

    def _schedule_auto_recheck(self) -> None:
        if self._closed or self._auto_test_started:
            return
        self._auto_test_started = True
        QTimer.singleShot(1500, self._maybe_start_auto_recheck)

    def _maybe_start_auto_recheck(self) -> None:
        if self._closed or self._is_testing() or self._zapret_busy or self._lists_busy:
            return
        days = self._recheck_days()
        if days <= 0:
            log.info("Автопроверка стратегий zapret отключена (0 дней)")
            return
        if not self._zapret.is_running():
            return
        if not self._zapret.recheck_due(days):
            return
        log.info("Автопроверка стратегий zapret: прошло больше %s дн. с последней проверки", days)
        if not self._begin_test(reason="auto", quiet=True):
            log.info("Автопроверка стратегий zapret не запущена")

    # ==================================================================
    # Состояние и отображение
    # ==================================================================
    def _refresh_proxy_state(self) -> None:
        if self._proxy_busy:
            return
        running = self._proxy.is_running()
        self._proxy_switch.setEnabled(not self._closed)
        self._proxy_switch.set_checked_silent(running)
        self._proxy_pill.setText(tr("Включён") if running else tr("Выключен"))
        self._proxy_pill.set_tone("on" if running else "off")
        self._connect_btn.setEnabled(running and not self._closed)

    def _refresh_zapret_state(self) -> None:
        if self._zapret_busy:
            return
        if self._is_testing():
            if self._test_btn.text() == tr("Проверить стратегии"):
                # Проверка могла быть запущена не через эту кнопку — синхронизируем.
                self._test_btn.setText(tr("Отменить проверку"))
                self._test_btn.setEnabled(True)
                self._zapret_switch.setEnabled(False)
                self._zapret_switch.set_checked_silent(False)
                self._zapret_pill.setText(tr("Проверка…"))
                self._zapret_pill.set_tone("busy")
                self._zapret_progress.setVisible(True)
            return
        if self._lists_busy:
            self._zapret_switch.setEnabled(False)
            self._test_btn.setEnabled(False)
            return
        running = self._zapret.is_running()
        idle = self._zapret_available and not self._closed
        self._zapret_switch.setEnabled(idle)
        self._zapret_switch.set_checked_silent(running)
        self._zapret_pill.setText(tr("Включён") if running else tr("Выключен"))
        self._zapret_pill.set_tone("on" if running else "off")
        if self._test_btn.text() != tr("Проверить стратегии"):
            self._test_btn.setText(tr("Проверить стратегии"))
        self._test_btn.setEnabled(idle)
        self._lists_btn.setEnabled(idle)
        self._update_strategy_label()

    def _refresh_states(self) -> None:
        self._refresh_proxy_state()
        self._refresh_zapret_state()
        self._emit_tool_state()

    def _update_strategy_label(self) -> None:
        if self._is_testing():
            return
        running_name = self._zapret.active_strategy()
        best = self._zapret.best_strategy()
        prefix = tr("Стратегия: ")
        if running_name:
            text = f"{prefix}{running_name}"
        elif best:
            text = f"{prefix}{best}{tr(' (будет запущена)')}"
        else:
            text = tr("Стратегия: —")
        self._zapret_strategy_label.setText(text)

    def _refresh_cache_info(self) -> None:
        strategies = self._zapret.strategies()
        cache = self._zapret.load_cache()
        best = str(cache.get("best") or "")
        try:
            updated = float(cache.get("updated_at") or 0.0)
        except (TypeError, ValueError):
            updated = 0.0
        parts: list[str] = []
        if best and updated > 0:
            when = time.strftime("%d.%m.%Y %H:%M", time.localtime(updated))
            parts.append(f"{tr('Последняя проверка: ')}{when}")
            parts.append(f"{tr('лучшая: ')}{best}")
            result = next(
                (item for item in cache.get("results") or [] if isinstance(item, dict) and item.get("name") == best),
                None,
            )
            if result is not None:
                ok_count = int(result.get("ok") or 0)
                ping_ok = int(result.get("ping_ok") or 0)
                ping_fail = int(result.get("ping_fail") or 0)
                parts.append(f"OK {ok_count}")
                if ping_ok + ping_fail > 0:
                    parts.append(f"Ping {ping_ok}/{ping_ok + ping_fail}")
        elif strategies:
            if DEFAULT_STRATEGY in strategies:
                parts.append(f"{tr('Проверка ещё не выполнялась — по умолчанию ')}{DEFAULT_STRATEGY}")
            else:
                parts.append(tr("Проверка ещё не выполнялась"))
        if strategies:
            parts.append(f"{tr('стратегий: ')}{len(strategies)}")
        if not self._zapret_available:
            parts.append(tr("native/zapret не найден"))
        self._zapret_details.setText(" · ".join(parts))

    # ==================================================================
    # Завершение
    # ==================================================================
    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._test_in_flight = False
        try:
            self._poll_timer.stop()
        except Exception:
            pass
        try:
            self._proxy.shutdown()
        except Exception:
            log.exception("Ошибка при остановке TgWsProxy")
        try:
            self._zapret.shutdown()
        except Exception:
            log.exception("Ошибка при остановке zapret")
