; Inno Setup script for the SmartGrocer Windows installer (see build_windows.bat).
; Installs the program to Program Files. The shop's data stays in
; %LOCALAPPDATA%\SmartGrocer and is never touched by installing, updating or uninstalling.
#define AppVersion "3.7.0"

[Setup]
AppId={{6C1F4E2A-9B0D-4C2E-9B7A-5D3A2B1C0E11}
AppName=SmartGrocer POS
AppVersion={#AppVersion}
AppPublisher=Balasuriya Group Software Solutions
DefaultDirName={autopf}\SmartGrocer
DefaultGroupName=SmartGrocer
OutputBaseFilename=SmartGrocer-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
CloseApplications=yes
UninstallDisplayName=SmartGrocer POS
SetupIconFile=smartgrocer.ico
UninstallDisplayIcon={app}\SmartGrocer.exe

[Files]
Source: "..\dist\SmartGrocer\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\SmartGrocer POS"; Filename: "{app}\SmartGrocer.exe"
Name: "{autodesktop}\SmartGrocer POS"; Filename: "{app}\SmartGrocer.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
; Allow the other tills, the phone scanner and the owner dashboard through Windows Firewall (shop network only).
Filename: "netsh"; Parameters: "advfirewall firewall add rule name=""SmartGrocer"" dir=in action=allow program=""{app}\SmartGrocer.exe"" profile=private"; Flags: runhidden
Filename: "{app}\SmartGrocer.exe"; Description: "Start SmartGrocer"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "netsh"; Parameters: "advfirewall firewall delete rule name=""SmartGrocer"""; Flags: runhidden; RunOnceId: "fw"
