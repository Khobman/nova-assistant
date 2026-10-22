; Nova's installer (Inno Setup 6, free). Built by the release pipeline:
;   ISCC.exe /DAppVersion=0.7.0 installer\nova.iss      ->  dist\Nova-Setup-0.7.0.exe
;
; Installs for the current user only (%LOCALAPPDATA%\Programs\Nova) - no administrator rights, which matters
; because Nova refuses to run as administrator. Your settings, models and memories live in %APPDATA%\Nova and
; are never touched by installing, updating or uninstalling.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E0B2C51-8F7A-4D3B-9C2E-4A7F1D5B9E03}
AppName=Nova
AppVersion={#AppVersion}
AppVerName=Nova {#AppVersion}
AppPublisher=Khobman
AppPublisherURL=https://github.com/Khobman/nova-releases
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Nova
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Nova-Setup-{#AppVersion}
SetupIconFile=..\assets\nova.ico
UninstallDisplayIcon={app}\Nova.exe
UninstallDisplayName=Nova
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=4
; Close a running Nova (it also closes itself before an update) and don't restart Windows.
CloseApplications=force
RestartApplications=no
SetupLogging=yes

[Tasks]
Name: "desktopicon"; Description: "Put Nova on my desktop"
Name: "startup"; Description: "Start Nova (in the tray) when I sign in to Windows"; Flags: unchecked

[InstallDelete]
; An update replaces the whole program folder, so files from older versions never linger.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Nova\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Nova"; Filename: "{app}\Nova.exe"; Comment: "Your personal assistant"
Name: "{userdesktop}\Nova"; Filename: "{app}\Nova.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Nova"; \
  ValueData: """{app}\Nova.exe"" --tray"; Tasks: startup; Flags: uninsdeletevalue

[Run]
; Opens Nova when the install or update finishes (also after a silent update started from inside Nova).
Filename: "{app}\Nova.exe"; Description: "Open Nova"; Flags: nowait postinstall; Check: ShouldOpenNova

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
// Automated tests install with /NOLAUNCH so Nova doesn't open on the build machine.
function ShouldOpenNova: Boolean;
begin
  Result := Pos('/NOLAUNCH', UpperCase(GetCmdTail)) = 0;
end;

// Nova's own "Start with Windows" switch (Settings - Startup) writes the same value - remove it either way.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Nova');
end;
