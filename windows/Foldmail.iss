#ifndef AppDisplayVersion
  #define AppDisplayVersion "0.3.6-beta.3"
#endif

[Setup]
AppId=com.foldmail.desktop.windows
AppName=Foldmail
AppVersion=0.3.6
AppVerName=Foldmail {#AppDisplayVersion}
AppPublisher=Foldmail
AppPublisherURL=https://github.com/rayyu999/Foldmail
AppSupportURL=https://github.com/rayyu999/Foldmail
AppUpdatesURL=https://github.com/rayyu999/Foldmail/releases
VersionInfoVersion=0.3.6.0
VersionInfoCompany=Foldmail
VersionInfoDescription=Foldmail 安装向导
VersionInfoProductName=Foldmail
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
WizardImageFile=wizard.bmp
WizardSmallImageFile=wizard-small.bmp
Compression=lzma2
SolidCompression=yes
OutputBaseFilename=Foldmail-0.3.6-Windows-x64-Setup
OutputDir=..\dist
CloseApplications=no

[Languages]
Name: "zhcn"; MessagesFile: "languages\ChineseSimplified.isl"

[Files]
Source: "..\dist\Foldmail\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Foldmail"; Filename: "{app}\Foldmail.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\Foldmail.exe"; Description: "立即启动 Foldmail {#AppDisplayVersion}"; Flags: postinstall nowait skipifsilent

[Code]
procedure InitializeWizard;
var
  Summary: TOutputMsgWizardPage;
begin
  Summary := CreateOutputMsgPage(wpWelcome,
    '安装概要',
    'Foldmail {#AppDisplayVersion} · Windows 64 位版',
    '此向导将把 Foldmail 安装到当前用户目录，无需管理员权限。' + #13#10 +
    '如已安装旧版本，将直接覆盖升级，现有账号、邮件和设置都会保留。' + #13#10 + #13#10 +
    '• 系统要求：Windows 10 22H2 及以上或 Windows 11（x64）。' + #13#10 +
    '• 首次启动需要 Microsoft Edge WebView2 运行时；如缺失，Foldmail 会提示打开官方下载页。' + #13#10 +
    '• 点击“下一步”可选择安装位置，然后开始安装。');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption :=
      'Foldmail {#AppDisplayVersion} 已安装完成。' + #13#10 + #13#10 +
      '勾选下方选项并点击“完成”即可立即启动，稍后也可以从开始菜单打开。';
end;
