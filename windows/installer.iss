; Inno Setup: one Setup.exe of what PyInstaller made (windows/build.py runs this with /DVersion=…)
#define Name "Taiko Replay Analyzer"

[Setup]
AppId={{6E5B0B1C-3D4D-4C5E-9A53-7A1C0D6F2B9E}
AppName={#Name}
AppVersion={#Version}
AppVerName={#Name} {#Version}
AppPublisher=AetherRitual
AppPublisherURL=https://github.com/AetherRitual/taiko-replay-analyzer
; For the current user: no administrator rights needed
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#Name}
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\build
OutputBaseFilename=TaikoReplayAnalyzer-Setup
SetupIconFile=..\build\icon.ico
UninstallDisplayIcon={app}\{#Name}.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: desktopicon; Description: "Put an icon on the desktop"

[InstallDelete]
; An update replaces everything: files the new version doesn't have would stay otherwise
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\build\dist\{#Name}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\{#Name}.exe"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\{#Name}.exe"; Tasks: desktopicon

[Registry]
; "Open in Taiko Replay Analyzer" in the right-click menu of replays; double-clicking one still opens osu!
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.osr\shell\TaikoReplayAnalyzer"; ValueType: string; ValueData: "Open in {#Name}"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.osr\shell\TaikoReplayAnalyzer"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#Name}.exe"
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.osr\shell\TaikoReplayAnalyzer\command"; ValueType: string; ValueData: """{app}\{#Name}.exe"" ""%1"""

[Run]
Filename: "{app}\{#Name}.exe"; Description: "Start {#Name}"; Flags: nowait postinstall skipifsilent
