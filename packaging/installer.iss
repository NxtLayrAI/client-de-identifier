; Inno Setup script: makes ClientDeidentifier-Setup.exe from the PyInstaller folder.
; Installs for the current user only, so no admin rights are needed.
#define AppVersion GetEnv("APP_VERSION")
#if AppVersion == ""
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6CAB1019-C428-49D9-8F63-BB59358BC572}
AppName=NxtLayr AI Client De-identifier
AppVersion={#AppVersion}
AppPublisher=NxtLayr AI
DefaultDirName={localappdata}\Programs\NxtLayr AI Client De-identifier
DefaultGroupName=NxtLayr AI Client De-identifier
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ClientDeidentifier-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
UninstallDisplayName=NxtLayr AI Client De-identifier

[Files]
Source: "..\dist\ClientDeidentifier\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\NxtLayr AI Client De-identifier"; Filename: "{app}\ClientDeidentifier.exe"
Name: "{userdesktop}\NxtLayr AI Client De-identifier"; Filename: "{app}\ClientDeidentifier.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Put a shortcut on the desktop"

[Run]
Filename: "{app}\ClientDeidentifier.exe"; Description: "Open NxtLayr AI Client De-identifier now"; Flags: nowait postinstall skipifsilent

; The client key file in %APPDATA%\NxtLayr De-identifier is deliberately left behind on uninstall.
