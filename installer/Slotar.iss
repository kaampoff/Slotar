; Скрипт установщика Slotar (Inno Setup 6/7)
; Программа ставится в %LOCALAPPDATA%\Programs\Slotar, данные - в %APPDATA%\Slotar.

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

#ifndef MyAppDir
  #define MyAppDir "..\dist\Slotar"
#endif

#define MyAppName "Slotar"
#define MyAppPublisher "kaampoff"
#define MyAppExeName "Slotar.exe"

[Setup]
AppId={{B7E4A1C2-5D3F-4E8A-9C61-7F2B8D4E1A93}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppComments=ХАБ приложений и игр для Windows: запуск, сценарии, библиотека, новинки, мониторинг и кастомизация
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=Output
OutputBaseFilename=SlotarSetup
SetupIconFile=..\src\resources\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
SetupLogging=yes
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=Slotar - app hub for Windows
VersionInfoProductName=Slotar
ShowLanguageDialog=no
ArchiveExtraction=full

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Ярлыки:"; Flags: checkedonce
Name: "autostart"; Description: "Запускать Slotar при входе в Windows (рекомендуется)"; GroupDescription: "Автозапуск:"; Flags: checkedonce

[Dirs]
Name: "{userappdata}\{#MyAppName}"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\themes"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\cache"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\logs"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\updates"; Permissions: users-modify; Flags: uninsneveruninstall

[Files]
Source: "{#MyAppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Драйвер VB-Audio Virtual Cable всегда входит в установщик (тихая установка ниже).
Source: "..\native\vbcable\*"; DestDir: "{app}\native\vbcable"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "Slotar - ХАБ приложений и игр"
Name: "{group}\Удалить {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "Slotar - ХАБ приложений и игр"; Tasks: desktopicon

[Run]
; Тихая установка драйвера VB-Audio Virtual Cable, если аудиоустройство CABLE Input отсутствует.
Filename: "{app}\native\vbcable\VBCABLE_Setup_x64.exe"; Parameters: "-i -h"; WorkingDir: "{app}\native\vbcable"; Flags: runhidden waituntilterminated; Check: NeedsVBCable; StatusMsg: "Устанавливаем виртуальный аудиокабель VB-Audio…"
; Тихая регистрация задачи Планировщика Windows с наивысшими правами (без UAC при входе).
Filename: "{app}\{#MyAppExeName}"; Parameters: "--register-autostart"; Flags: runhidden waituntilterminated; Tasks: autostart; StatusMsg: "Настраиваем автозапуск Slotar…"
; Обычный запуск после установки в интерактивном режиме (с правами установщика, без ошибки 740).
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить Slotar"; Flags: nowait postinstall skipifsilent runascurrentuser
; Перезапуск после тихого обновления (установщик вызывается с параметром /RESTART=1).
Filename: "{app}\{#MyAppExeName}"; Flags: nowait runascurrentuser; Check: IsUpdateRestart

[UninstallRun]
Filename: "schtasks.exe"; Parameters: "/Delete /TN ""Slotar Autostart"" /F"; Flags: runhidden; RunOnceId: "DeleteSlotarAutostart"
; Завершаем только собственный winws.exe из папки Slotar (чужие/служба zapret не трогаются).
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Get-Process winws -ErrorAction SilentlyContinue | Where-Object Path -eq '{app}\native\zapret\bin\winws.exe' | Stop-Process -Force -ErrorAction SilentlyContinue"""; Flags: runhidden; RunOnceId: "StopSlotarZapretWinws"

[Code]
function IsUpdateRestart(): Boolean;
begin
  Result := ExpandConstant('{param:RESTART|0}') = '1';
end;

function CableInputDevicePresent(): Boolean;
var
  ResultCode: Integer;
begin
  Result := Exec(
    'powershell.exe',
    '-NoProfile -ExecutionPolicy Bypass -Command "$r = Get-ChildItem ''HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'' -ErrorAction SilentlyContinue | ForEach-Object { $p = Join-Path $_.PSPath ''Properties''; if (Test-Path $p) { (Get-ItemProperty $p).PSObject.Properties.Value } }; if ($r -match ''CABLE Input'') { exit 0 } else { exit 1 }"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode
  );
  Result := Result and (ResultCode = 0);
end;

function NeedsVBCable(): Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\native\vbcable\VBCABLE_Setup_x64.exe')) and not CableInputDevicePresent();
end;

function VBCableSetupExists(): Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\native\vbcable\VBCABLE_Setup_x64.exe'));
end;
