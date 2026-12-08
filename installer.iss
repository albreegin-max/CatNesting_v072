[Setup]
AppName=CatNesting
AppVersion=0.7.2
DefaultDirName={autopf}\CatNesting
DefaultGroupName=CatNesting
SetupIconFile=assets\CatNesting.ico
UninstallDisplayIcon={app}\CatNesting.exe
OutputBaseFilename=CatNesting-Setup
Compression=lzma
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Files]
Source: "dist\CatNesting\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\CatNesting"; Filename: "{app}\CatNesting.exe"; IconFilename: "{app}\CatNesting.exe"
Name: "{autodesktop}\CatNesting"; Filename: "{app}\CatNesting.exe"; IconFilename: "{app}\CatNesting.exe"

[Run]
Filename: "{app}\CatNesting.exe"; Description: "Запустить CatNesting"; Flags: nowait postinstall skipifsilent
