; Orbit Play's Windows setup program: a Start menu entry and an uninstaller, for this user only.
; Built by tools/package.py with Inno Setup 6 (ISCC), from the same app folder as the zip.
;
; The app goes into its own folder inside the install folder, under the name the zip uses, so the
; app's self-update (orbit_play/updater.py), which swaps that whole folder for the new release's,
; keeps working and never touches the uninstaller beside it. Nothing needs administrator rights.
#define Version GetEnv("ORBIT_PLAY_VERSION")
#define Folder GetEnv("ORBIT_PLAY_FOLDER")
#define Output GetEnv("ORBIT_PLAY_OUTPUT")
#define Icon GetEnv("ORBIT_PLAY_ICON")

[Setup]
; The same ID in every version: a newer setup replaces an older install. updater.py uses it to
; keep the version in Windows' list of installed apps right after a self-update.
AppId={{8E6C1F0B-5C0F-4B3A-9E07-0E3B6A0C5D21}
AppName=Orbit Play
AppVersion={#Version}
AppVerName=Orbit Play {#Version}
AppPublisher=Orbit
AppPublisherURL=https://orbitplay.dev
AppSupportURL=https://github.com/saawant12/orbit-play-ps5/issues
DefaultDirName={localappdata}\Programs\Orbit Play
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir={#Output}
OutputBaseFilename=OrbitPlay-{#Version}-windows-x64-setup
SetupIconFile={#Icon}
UninstallDisplayName=Orbit Play
UninstallDisplayIcon={app}\Orbit Play\OrbitPlay.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; A copy that updated itself holds files no setup listed: start from an empty app folder.
Type: filesandordirs; Name: "{app}\Orbit Play"

[Files]
Source: "{#Folder}\*"; DestDir: "{app}\Orbit Play"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Orbit Play"; Filename: "{app}\Orbit Play\OrbitPlay.exe"
Name: "{autodesktop}\Orbit Play"; Filename: "{app}\Orbit Play\OrbitPlay.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Orbit Play\OrbitPlay.exe"; Description: "{cm:LaunchProgram,Orbit Play}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; The app folder as the last self-update left it, and what an interrupted update may have left.
; Pairings and settings live in %APPDATA%\Orbit Play and are kept.
Type: filesandordirs; Name: "{app}\Orbit Play"
Type: filesandordirs; Name: "{app}\.Orbit Play.update"
Type: filesandordirs; Name: "{app}\.Orbit Play.old"
