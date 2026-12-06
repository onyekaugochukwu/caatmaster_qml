; One-click, per-user installer for CaatMaster (no administrator rights needed).
; Build: iscc /DAppVersion=1.0.0 installer\CaatMaster.iss   (after pyinstaller)
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{5E3A7F1C-2B7D-4C59-9C2E-CA47A57E2026}
AppName=CaatMaster
AppVersion={#AppVersion}
AppPublisher=CaatMaster
DefaultDirName={localappdata}\Programs\CaatMaster
DefaultGroupName=CaatMaster
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
OutputDir=..\dist
OutputBaseFilename=CaatMaster-Setup-{#AppVersion}
SetupIconFile=..\assets\caatmaster.ico
UninstallDisplayIcon={app}\CaatMaster.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes
CloseApplications=yes

[Files]
Source: "..\dist\CaatMaster\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\CaatMaster"; Filename: "{app}\CaatMaster.exe"
Name: "{userdesktop}\CaatMaster"; Filename: "{app}\CaatMaster.exe"

[Registry]
; .caat projects open in CaatMaster (current user only)
Root: HKCU; Subkey: "Software\Classes\.caat"; ValueType: string; ValueName: ""; ValueData: "CaatMaster.Project"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\CaatMaster.Project"; ValueType: string; ValueName: ""; ValueData: "CaatMaster project"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\CaatMaster.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\CaatMaster.exe,0"
Root: HKCU; Subkey: "Software\Classes\CaatMaster.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\CaatMaster.exe"" --open ""%1"""

[Run]
Filename: "{app}\CaatMaster.exe"; Description: "Start CaatMaster"; Flags: nowait postinstall skipifsilent
