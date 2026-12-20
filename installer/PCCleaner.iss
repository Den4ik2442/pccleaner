; PC Cleaner — установщик (Inno Setup 6).
; Собирается командой: build_installer.bat   (в корне проекта)
; Результат: installer\Output\PCCleaner_<версия>_Setup.exe (версия берётся из файла VERSION через build_installer.bat)

#define AppName "PC Cleaner"
; Версию передаёт build_installer.bat: ISCC /DAppVersion=... /DAppVerShort=...
#ifndef AppVersion
  #define AppVersion "2.7.0"
#endif
#ifndef AppVerShort
  #define AppVerShort "2_7"
#endif
#define AppPublisher "Den4ik2442"
#define AppExe "PCCleaner.exe"

[Setup]
; GUID закрепляет приложение: новая версия ставится поверх старой, а не рядом.
AppId={{6E2D7B1C-5C0A-4D8F-9B7E-2F4A1C9D3E52}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\PCCleaner
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=Output
OutputBaseFilename=PCCleaner_{#AppVerShort}_Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
; Программа ставится в Program Files, поэтому нужны права администратора (окно UAC).
PrivilegesRequired=admin
CloseApplications=yes
; Автообновление: установщик сам закрывает запущенный PC Cleaner и открывает новую версию после установки.
RestartApplications=yes
CloseApplicationsFilter=*.exe

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
; Ярлык на рабочем столе включён по умолчанию, галочку можно снять.
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\PCCleaner\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Удалить {#AppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "Запустить {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Закрыть программу, если она запущена, чтобы файлы удалились.
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im {#AppExe}"; Flags: runhidden; RunOnceId: "KillPCCleaner"

[Code]
// При удалении убираем запись «Запускать с Windows», если пользователь её включал в Настройках.
// Журналы и настройки в %LOCALAPPDATA%\PCCleaner не трогаем: это данные пользователя.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'PCCleaner');
end;
