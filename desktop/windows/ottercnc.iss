; Inno Setup script for OtterCNC on Windows (run by build.sh: iscc /DAppVersion=... /DSourceDir=... /O<dist>).
; Per-user install (no admin): %LOCALAPPDATA%\Programs\OtterCNC. Data lives in %APPDATA%\OtterCNC and is
; kept on uninstall. Requires the Edge WebView2 runtime (part of Windows 10 21H2+ and Windows 11).
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\OtterCNC"
#endif

[Setup]
AppId={{6C1C9E2B-6F57-4C55-9C29-5E3D2B0E7A11}
AppName=OtterCNC
AppVersion={#AppVersion}
AppPublisher=OtterCNC
DefaultDirName={localappdata}\Programs\OtterCNC
DefaultGroupName=OtterCNC
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputBaseFilename=OtterCNC-Setup
SetupIconFile=..\build\OtterCNC.ico
UninstallDisplayIcon={app}\OtterCNC.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

; An update (the app runs this with /SILENT /DIR=<install>, studio_desktop/install.py) replaces the
; frozen runtime whole, so no module of the old build lingers. Data in %APPDATA% is not touched.
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\OtterCNC"; Filename: "{app}\OtterCNC.exe"
Name: "{autodesktop}\OtterCNC"; Filename: "{app}\OtterCNC.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Registry]
; .studio belongs to OtterCNC; G-code, SVG and DXF get OtterCNC in "Open with" without taking them over.
Root: HKCU; Subkey: "Software\Classes\.studio"; ValueType: string; ValueName: ""; ValueData: "OtterCNC.Document"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\OtterCNC.Document"; ValueType: string; ValueName: ""; ValueData: "OtterCNC Document"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\OtterCNC.Document\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\OtterCNC.exe,0"
Root: HKCU; Subkey: "Software\Classes\OtterCNC.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\OtterCNC.exe"" ""%1"""
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\OtterCNC.exe"" ""%1"""; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\SupportedTypes"; ValueType: string; ValueName: ".nc"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\SupportedTypes"; ValueType: string; ValueName: ".gcode"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\SupportedTypes"; ValueType: string; ValueName: ".ngc"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\SupportedTypes"; ValueType: string; ValueName: ".tap"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\SupportedTypes"; ValueType: string; ValueName: ".svg"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\SupportedTypes"; ValueType: string; ValueName: ".dxf"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\OtterCNC.exe\SupportedTypes"; ValueType: string; ValueName: ".studio"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\.nc\OpenWithProgids"; ValueType: string; ValueName: "OtterCNC.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.gcode\OpenWithProgids"; ValueType: string; ValueName: "OtterCNC.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.svg\OpenWithProgids"; ValueType: string; ValueName: "OtterCNC.Document"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\.dxf\OpenWithProgids"; ValueType: string; ValueName: "OtterCNC.Document"; ValueData: ""; Flags: uninsdeletevalue

[Run]
Filename: "{app}\OtterCNC.exe"; Description: "Start OtterCNC"; Flags: nowait postinstall skipifsilent
