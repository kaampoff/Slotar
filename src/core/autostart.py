"""Автозапуск Slotar при входе в Windows через Планировщик заданий (без окна UAC)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

TASK_NAME = "Slotar Autostart"


def _run_hidden(cmd: list[str]) -> subprocess.CompletedProcess:
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="cp866",
        errors="replace",
        startupinfo=si,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _launch_parts() -> tuple[str, str, str]:
    """(exe, arguments, working_dir) для задачи автозапуска."""
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return exe, "--autostart", str(Path(exe).parent)
    script = Path(__file__).resolve().parents[1] / "main.py"
    exe_path = Path(sys.executable).resolve()
    pythonw = exe_path.with_name("pythonw.exe")
    exe = str(pythonw if pythonw.exists() else exe_path)
    return exe, f'"{script}" --autostart', str(script.parent)


def target_command() -> str:
    exe, args, _ = _launch_parts()
    return f'"{exe}" {args}'.strip()


def _current_user() -> str:
    try:
        res = _run_hidden(["whoami"])
        user = (res.stdout or "").strip()
        if user:
            return user
    except Exception:
        pass
    domain = os.getenv("USERDOMAIN", "")
    name = os.getenv("USERNAME", "")
    return f"{domain}\\{name}" if domain else name


def build_task_xml() -> str:
    exe, args, workdir = _launch_parts()
    user = escape(_current_user())
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Slotar — автозапуск пульта приложений при входе в Windows</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user}</UserId>
      <Delay>PT6S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>{escape(args)}</Arguments>
      <WorkingDirectory>{escape(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def is_autostart_enabled() -> bool:
    try:
        res = _run_hidden(["schtasks.exe", "/Query", "/TN", TASK_NAME])
        return res.returncode == 0
    except Exception:
        return False


def enable_autostart() -> tuple[bool, str]:
    xml = build_task_xml()
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-16") as handle:
            handle.write(xml)
            tmp_path = handle.name
        res = _run_hidden(["schtasks.exe", "/Create", "/F", "/TN", TASK_NAME, "/XML", tmp_path])
        if res.returncode == 0:
            return True, "Автозапуск при входе в Windows включён"
        message = (res.stderr or res.stdout or "").strip()
        return False, message or "Не удалось создать задачу автозапуска (нужны права администратора)"
    except Exception as exc:
        return False, str(exc)
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass


def disable_autostart() -> tuple[bool, str]:
    if not is_autostart_enabled():
        return True, "Автозапуск уже выключен"
    try:
        res = _run_hidden(["schtasks.exe", "/Delete", "/TN", TASK_NAME, "/F"])
        if res.returncode == 0:
            return True, "Автозапуск при входе в Windows выключен"
        message = (res.stderr or res.stdout or "").strip()
        return False, message or "Не удалось удалить задачу автозапуска"
    except Exception as exc:
        return False, str(exc)
