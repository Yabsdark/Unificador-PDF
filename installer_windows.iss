#define MyAppName "Unificador de PDFs"
#define MyAppVersion "2026.2.0.0"
#define MyAppVersionShort "2026.2"
#define MyAppPublisher "Yabsdark"
#define MyAppExeName "UnificadorPDF.exe"
#define MyAppURL "https://github.com"

[Setup]
AppId={{E5B9332D-35A2-498E-8CC2-0A5F21C31B1A}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersionShort}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
AppCopyright=Copyright (C) 2026 {#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName}
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
DefaultDirName={autopf}\UnificadorPDF
DefaultGroupName=UnificadorPDF
AllowNoIcons=yes
OutputDir=release
OutputBaseFilename=UnificadorPDF-Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
Uninstallable=yes
CreateUninstallRegKey=yes
UpdateUninstallLogAppName=yes
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
MinVersion=10.0
LicenseFile=installer\EULA.rtf
; Descomenta y configura SignTool si tienes certificado de firma de codigo (Authenticode):
; SignTool=signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /f "C:\ruta\certificado.pfx" /p "TU_PASSWORD" $f

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el escritorio"; GroupDescription: "Accesos directos:"

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
; Inno Setup genera automaticamente unins000.exe (desinstalador) en {app}

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "Unir y dividir PDFs, Excel y mas"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"; Comment: "Quitar el programa del equipo"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; Comment: "Unificador de PDFs"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  appDataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    appDataDir := ExpandConstant('{userappdata}\UnificadorPDF');
    if DirExists(appDataDir) then
    begin
      if MsgBox(
        '¿Deseas eliminar también la licencia guardada y la configuración local?' + #13#10 +
        appDataDir,
        mbConfirmation, MB_YESNO) = IDYES then
      begin
        DelTree(appDataDir, True, True, True);
      end;
    end;
  end;
end;
