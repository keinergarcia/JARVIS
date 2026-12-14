; JARVIS · instalador base para Inno Setup 6
; Compilar con: ISCC.exe installer\JARVIS.iss
; No incluye .venv, modelos, datos ni credenciales.

#define MyAppName "JARVIS"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "JARVIS Project"
#define MyAppURL "https://opencode.ai"

[Setup]
AppId={{B7E3F1A2-6C4D-4E8A-9F10-123456789ABC}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\JARVIS
DefaultGroupName=JARVIS
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=JARVIS-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=JARVIS Desktop Vision & Voice
SetupLogging=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el escritorio"; GroupDescription: "Accesos directos:"
Name: "setupenv"; Description: "Configurar entorno Python ahora (requiere Python y descarga dependencias)"; GroupDescription: "Configuración inicial:"; Flags: unchecked

[Files]
Source: "..\jarvis\*"; DestDir: "{app}\jarvis"; Flags: recursesubdirs createallsubdirs ignoreversion; Excludes: "__pycache__\*,*.pyc"
Source: "..\dashboard\*"; DestDir: "{app}\dashboard"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\mcp-server\*"; DestDir: "{app}\mcp-server"; Flags: recursesubdirs createallsubdirs ignoreversion; Excludes: "__pycache__\*,*.pyc"
Source: "..\skills\*"; DestDir: "{app}\skills"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\opencode-plugin\dist\*"; DestDir: "{app}\opencode-plugin\dist"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\opencode-plugin\package.json"; DestDir: "{app}\opencode-plugin"; Flags: ignoreversion
Source: "..\opencode-plugin\package-lock.json"; DestDir: "{app}\opencode-plugin"; Flags: ignoreversion
Source: "..\opencode-plugin\tsconfig.json"; DestDir: "{app}\opencode-plugin"; Flags: ignoreversion
Source: "..\scripts\*"; DestDir: "{app}\scripts"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\config\jarvis.example.json"; DestDir: "{app}\config"; Flags: ignoreversion
Source: "..\config\config.schema.json"; DestDir: "{app}\config"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\pytest.ini"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\*"; DestDir: "{app}\docs"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\tests\test_*.py"; DestDir: "{app}\tests"; Flags: ignoreversion; Excludes: "__pycache__\*,*.pyc"
Source: "..\tests\fixtures\vlm-test.png"; DestDir: "{app}\tests\fixtures"; Flags: ignoreversion

[Dirs]
Name: "{app}\data"; Permissions: users-modify
Name: "{app}\models"; Permissions: users-modify
Name: "{app}\config"; Permissions: users-modify

[Icons]
Name: "{group}\JARVIS"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\start.ps1"""; WorkingDir: "{app}"
Name: "{group}\Detener JARVIS"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\stop.ps1"""; WorkingDir: "{app}"
Name: "{group}\JARVIS en segundo plano"; Filename: "powershell.exe"; Parameters: "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\scripts\start-background.ps1"""; WorkingDir: "{app}"
Name: "{group}\Activar inicio automático"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\install-autostart.ps1"""; WorkingDir: "{app}"
Name: "{group}\Dashboard JARVIS"; Filename: "http://127.0.0.1:8765/dashboard"
Name: "{group}\Documentación"; Filename: "{app}\docs\SETUP.md"
Name: "{userdesktop}\JARVIS"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\start.ps1"""; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\setup.ps1"""; WorkingDir: "{app}"; Description: "Configurar Python, dependencias y modelos"; Flags: postinstall nowait skipifsilent; Tasks: setupenv
Filename: "{app}\scripts\open-dashboard.ps1"; Parameters: ""; WorkingDir: "{app}"; Description: "Abrir el dashboard"; Flags: postinstall nowait skipifsilent unchecked

[UninstallDelete]
Type: filesandordirs; Name: "{app}\data"
Type: filesandordirs; Name: "{app}\models"
