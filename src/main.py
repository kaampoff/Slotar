"""Точка входа Slotar.

Запуск из исходников:
    .venv\\Scripts\\python.exe src\\main.py

Служебные ключи:
    --autostart              тихий старт в трей + запуск отмеченных приложений/сценариев
    --register-autostart     создать задачу Планировщика Windows (вызывается установщиком)
    --unregister-autostart   удалить задачу Планировщика Windows
    --self-test              проверить сканер библиотеки и выйти (код 0 - успех)
    --smoke-test [файл.png]  открыть окно, сохранить снимок и выйти (проверка сборки)
    --version                вывести версию
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
import traceback
from pathlib import Path

# Позволяет запускать файл напрямую из VS Code и из любой рабочей папки.
SRC_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = SRC_ROOT.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _handle_cli() -> int | None:
    args = [a.lower() for a in sys.argv[1:]]
    if "--version" in args:
        from core.version import __version__

        print(__version__)
        return 0
    from core.logger import setup_logging
    from core.paths import ensure_dirs

    ensure_dirs()
    log = setup_logging()
    if "--register-autostart" in args or "--unregister-autostart" in args:
        from core import autostart

        if "--register-autostart" in args:
            ok, message = autostart.enable_autostart()
            log.info("Регистрация автозапуска: %s (%s)", ok, message)
            return 0 if ok else 1
        ok, message = autostart.disable_autostart()
        log.info("Удаление автозапуска: %s (%s)", ok, message)
        return 0 if ok else 1
    if "--self-test" in args:
        from core.app_scanner import scan_installed_apps

        try:
            apps = scan_installed_apps()
        except Exception as exc:  # pragma: no cover - используется при проверке сборки
            log.exception("SELF_TEST library failed: %s", exc)
            return 1
        log.info("SELF_TEST library: найдено программ - %s", len(apps))
        return 0 if apps else 1
    return None


def _set_app_user_model_id() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Slotar.Launcher.1")
    except Exception:
        pass


def main() -> int:
    cli_result = _handle_cli()
    if cli_result is not None:
        return cli_result

    args = [a.lower() for a in sys.argv[1:]]
    start_minimized = "--autostart" in args

    # Служебный режим для проверки собранного EXE: открыть окно, сохранить снимок и выйти.
    smoke_target = ""
    raw_args = sys.argv[1:]
    for index, raw in enumerate(raw_args):
        low = raw.lower()
        if low == "--smoke-test":
            if index + 1 < len(raw_args) and not raw_args[index + 1].startswith("--"):
                smoke_target = raw_args[index + 1]
            else:
                smoke_target = str(Path(os.getenv("SLOTAR_DATA_DIR") or Path.home()) / "slotar-smoke.png")
        elif low.startswith("--smoke-test="):
            smoke_target = raw.split("=", 1)[1]

    _set_app_user_model_id()
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication, QMessageBox

    from core.config import ConfigStore
    from core.icons import app_icon
    from core.logger import setup_logging
    from core.paths import ensure_dirs
    from core.single_instance import SingleInstance
    from core.version import APP_NAME, __version__
    from ui.main_window import MainWindow

    ensure_dirs()
    log = setup_logging()

    # Масштаб интерфейса применяется на уровне Qt до создания QApplication; язык — до создания виджетов.
    boot_settings: dict = {}
    try:
        from core.config import ConfigStore as _BootConfig

        boot_settings = _BootConfig().settings()
        scale_value = int(boot_settings.get("ui_scale") or 100)
        if scale_value not in (100, 110, 125, 150):
            scale_value = 100
        if scale_value != 100:
            os.environ["QT_SCALE_FACTOR"] = f"{scale_value / 100.0:.2f}"
        else:
            os.environ.pop("QT_SCALE_FACTOR", None)
    except Exception:
        boot_settings = {}
    try:
        from core import i18n as _i18n

        _i18n.set_language(str(boot_settings.get("language") or "ru"))
        _i18n.install_ui_translator()
    except Exception:
        pass

    try:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    except Exception:
        pass

    qt_app = QApplication([sys.argv[0]])
    qt_app.setApplicationName(APP_NAME)
    qt_app.setApplicationDisplayName(APP_NAME)
    qt_app.setOrganizationName(APP_NAME)
    qt_app.setApplicationVersion(__version__)
    qt_app.setWindowIcon(app_icon())
    qt_app.setQuitOnLastWindowClosed(False)
    qt_app.setStyle("Fusion")

    def excepthook(exc_type, exc_value, exc_tb) -> None:
        log.error("Необработанное исключение:\n%s", "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
        try:
            box = QMessageBox()
            box.setIcon(QMessageBox.Critical)
            box.setWindowTitle("Slotar - ошибка")
            box.setText("В работе Slotar произошла ошибка.")
            box.setInformativeText(str(exc_value))
            box.setDetailedText("".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
            box.exec()
        except Exception:
            pass

    sys.excepthook = excepthook

    instance = SingleInstance(qt_app)
    desired_message = "autostart" if start_minimized else "show"
    if not instance.acquire():
        for _attempt in range(8):
            if instance.notify_existing(desired_message, timeout_ms=500):
                break
            time.sleep(0.12)
        log.info("Slotar уже запущен - передали сигнал «%s» первому экземпляру", desired_message)
        return 0
    # Старая сборка могла работать без мьютекса: не создаём второй экземпляр поверх неё.
    if instance.notify_existing("ping", timeout_ms=250):
        instance.notify_existing(desired_message)
        instance.release()
        log.info("Slotar уже запущен - передали сигнал «%s» первому экземпляру", desired_message)
        return 0
    if not instance.listen():
        log.warning("Не удалось занять локальный сокет; продолжаем работу под защитой мьютекса")

    from core import logger as loglib

    config = ConfigStore()
    log.info(
        "Создание главного окна (приложений=%s, сценариев=%s, ОС=%s, Python=%s)",
        len(config.apps()),
        len(config.scenarios()),
        sys.getwindowsversion().platform_version if hasattr(sys.getwindowsversion(), "platform_version") else sys.platform,
        sys.version.split()[0],
    )
    window = MainWindow(config, instance=instance, start_minimized=start_minimized)
    instance.message_received.connect(window.handle_instance_message)
    qt_app.aboutToQuit.connect(instance.release)
    qt_app.aboutToQuit.connect(window._save_geometry)
    qt_app.aboutToQuit.connect(window.soundpad_page.shutdown)
    qt_app.aboutToQuit.connect(window.slx_page.shutdown)
    qt_app.aboutToQuit.connect(window.internet_page.shutdown)
    qt_app.aboutToQuit.connect(loglib.stop_watchdog)
    qt_app.aboutToQuit.connect(lambda: log.info("Slotar завершает работу"))
    window.begin(start_minimized=start_minimized)
    log.info("Slotar %s запущен (PID=%s, admin=%s, minimized=%s)", __version__, os.getpid(), _is_admin(), start_minimized)

    from PySide6.QtCore import QTimer as _MainTimer

    _beat = {"t": time.time()}

    def _heartbeat_tick() -> None:
        now = time.time()
        gap = now - _beat["t"]
        _beat["t"] = now
        if gap > 4.0:
            log.warning("Интерфейс не отвечал %.1f с - проверьте отчёт о зависании", gap)
            loglib.note_ui_gap(gap)
        loglib.heartbeat("работа")

    _heartbeat_timer = _MainTimer(qt_app)
    _heartbeat_timer.setInterval(1000)
    _heartbeat_timer.timeout.connect(_heartbeat_tick)
    _heartbeat_timer.start()
    loglib.enable_faulthandler(timeout=10.0)
    loglib.heartbeat("работа")

    def _window_hwnd() -> int:
        try:
            return int(window.winId())
        except Exception:
            return 0

    loglib.start_watchdog(stall_timeout=6.0, check_every=1.0, window_title=APP_NAME, window_getter=_window_hwnd)

    if smoke_target:
        from PySide6.QtCore import QTimer

        def smoke_finish() -> None:
            target = Path(smoke_target).expanduser()
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                ok = window.grab().save(str(target), "PNG")
            except Exception:
                ok = False
            log.info("SMOKE_TEST %s -> %s", "OK" if ok else "FAILED", target)
            window._force_quit = True
            window._tick_timer.stop()
            window.close()
            qt_app.exit(0 if ok else 2)

        QTimer.singleShot(1800, smoke_finish)

    return int(qt_app.exec())


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())
