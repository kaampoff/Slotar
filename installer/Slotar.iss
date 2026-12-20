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
#ifdef VBCableZip
Name: "vbcable"; Description: "Установить виртуальный кабель VB-Audio Virtual Cable для саундпада"; GroupDescription: "Саундпад:"; Flags: checkedonce
#endif

[Dirs]
Name: "{userappdata}\{#MyAppName}"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\themes"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\cache"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\logs"; Permissions: users-modify; Flags: uninsneveruninstall
Name: "{userappdata}\{#MyAppName}\updates"; Permissions: users-modify; Flags: uninsneveruninstall

[Files]
Source: "{#MyAppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef VBCableZip
Source: "{#VBCableZip}"; DestDir: "{tmp}\vbcable"; Flags: ignoreversion deleteafterinstall; Tasks: vbcable
#endif

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "Slotar - ХАБ приложений и игр"
Name: "{group}\Удалить {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "Slotar - ХАБ приложений и игр"; Tasks: desktopicon

[Run]
#ifdef VBCableZip
; Распаковка встроенного архива VB-Cable и запуск его установщика (если выбран пункт саундпада).
Filename: "{sys}\tar.exe"; Parameters: "-xf ""{tmp}\vbcable\VBCABLE_Driver_Pack43.zip"" -C ""{tmp}\vbcable"""; Flags: runhidden waituntilterminated; Tasks: vbcable; StatusMsg: "Распаковываем виртуальный кабель VB-Audio…"
Filename: "{tmp}\vbcable\VBCABLE_Setup_x64.exe"; Parameters: "-i -h"; WorkingDir: "{tmp}\vbcable"; Flags: runhidden waituntilterminated; Tasks: vbcable; Check: VBCableSetupExists; StatusMsg: "Устанавливаем виртуальный кабель VB-Audio…"
#endif
; Тихая регистрация задачи Планировщика Windows с наивысшими правами (без UAC при входе).
Filename: "{app}\{#MyAppExeName}"; Parameters: "--register-autostart"; Flags: runhidden waituntilterminated; Tasks: autostart; StatusMsg: "Настраиваем автозапуск Slotar…"
; Обычный запуск после установки в интерактивном режиме (с правами установщика, без ошибки 740).
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить Slotar"; Flags: nowait postinstall skipifsilent runascurrentuser
; Перезапуск после тихого обновления (установщик вызывается с параметром /RESTART=1).
Filename: "{app}\{#MyAppExeName}"; Flags: nowait runascurrentuser; Check: IsUpdateRestart

[UninstallRun]
Filename: "schtasks.exe"; Parameters: "/Delete /TN ""Slotar Autostart"" /F"; Flags: runhidden; RunOnceId: "DeleteSlotarAutostart"

[Code]
function IsUpdateRestart(): Boolean;
begin
  Result := ExpandConstant('{param:RESTART|0}') = '1';
end;

function VBCableSetupExists(): Boolean;
begin
  Result := FileExists(ExpandConstant('{tmp}\vbcable\VBCABLE_Setup_x64.exe'));
end;
