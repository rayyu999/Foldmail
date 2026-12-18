[Setup]
AppId=com.foldmail.desktop.windows
AppName=Foldmail
AppVersion=0.3.6
AppPublisher=Foldmail
VersionInfoVersion=0.3.6.0
DefaultDirName={localappdata}\Programs\Foldmail
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=no
MinVersion=10.0.19045
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=Foldmail.ico
UninstallDisplayIcon={app}\Foldmail.exe
AppMutex=Local\Foldmail.Desktop
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
OutputBaseFilename=Foldmail-0.3.6-Windows-x64-Setup
OutputDir=..\dist
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
#if FileExists(AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl")
Name: "zhcn"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#endif

[Files]
Source: "..\dist\Foldmail\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Foldmail"; Filename: "{app}\Foldmail.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\Foldmail.exe"; Description: "{cm:LaunchProgram,Foldmail}"; Flags: postinstall nowait skipifsilent
