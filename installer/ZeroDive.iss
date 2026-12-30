; ZeroDive Windows Per-User Installer (Inno Setup 6)
; Built from source in GitHub Actions - no admin privileges required.
#ifndef AppVersion
  #define AppVersion "1.0.8"
#endif
#ifndef AppTag
  #define AppTag "v1.0.8"
#endif
#ifndef SourceExe
  #define SourceExe "..\dist\ZeroDive-v1.0.8-Portable.exe"
#endif

[Setup]
AppId={{9F2E4A3D-7B8C-4E1A-A5D2-6C1B8E0F4A92}
AppName=ZeroDive
AppVersion={#AppVersion}
AppVerName=ZeroDive {#AppTag}
AppPublisher=skyzea1
AppPublisherURL=https://github.com/skyzea1/zero-dive
AppSupportURL=https://github.com/skyzea1/zero-dive/releases
DefaultDirName={autopf}\ZeroDive
DefaultGroupName=ZeroDive
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ZeroDive-{#AppTag}-Setup
SetupIconFile=..\zerodive\zerodive.ico
UninstallDisplayIcon={app}\ZeroDive.exe
UninstallDisplayName=ZeroDive ({#AppTag})
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startup"; Description: "Start ZeroDive automatically when Windows starts"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "{#SourceExe}"; DestDir: "{app}"; DestName: "ZeroDive.exe"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\ZeroDive"; Filename: "{app}\ZeroDive.exe"
Name: "{autodesktop}\ZeroDive"; Filename: "{app}\ZeroDive.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ZeroDive"; ValueData: """{app}\ZeroDive.exe"""; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\ZeroDive.exe"; Description: "{cm:LaunchProgram,ZeroDive}"; Flags: nowait postinstall skipifsilent
