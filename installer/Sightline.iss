; Sightline Windows Per-User Installer (Inno Setup 6)
; Built from source in GitHub Actions - no admin privileges required.
; Uses fast --onedir layout so Sightline launches immediately without per-run temp extraction.
#ifndef AppVersion
  #define AppVersion "2.0.6"
#endif
#ifndef AppTag
  #define AppTag "v2.0.6"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\Sightline"
#endif

[Setup]
AppId={{4E8B2D71-9C3A-4F62-B10E-8A5D3C7E9124}
AppName=Sightline
AppVersion={#AppVersion}
AppVerName=Sightline {#AppTag}
AppPublisher=skyzea1
AppPublisherURL=https://github.com/skyzea1/sightline
AppSupportURL=https://github.com/skyzea1/sightline/releases
DefaultDirName={autopf}\Sightline
DefaultGroupName=Sightline
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Sightline-{#AppTag}-Setup
SetupIconFile=..\sightline\sightline.ico
UninstallDisplayIcon={app}\Sightline.exe
UninstallDisplayName=Sightline ({#AppTag})
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
CloseApplicationsFilter=*.exe
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startup"; Description: "Start Sightline automatically when Windows starts"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Sightline"; Filename: "{app}\Sightline.exe"
Name: "{autodesktop}\Sightline"; Filename: "{app}\Sightline.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Sightline"; ValueData: """{app}\Sightline.exe"""; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\Sightline.exe"; Description: "{cm:LaunchProgram,Sightline}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\Sightline.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent
