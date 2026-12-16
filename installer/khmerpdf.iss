; Inno Setup script - builds dist\KhmerPDF-Setup-<version>.exe
; Build:  iscc /DAppVersion=0.1.0 installer\khmerpdf.iss

#ifndef AppVersion
  #define AppVersion "0.7.12"
#endif
#define AppName "KhmerPDF Editor"
#define AppExe "KhmerPDF.exe"

[Setup]
AppId={{6B3E1C52-7A0F-4E8B-9C1D-2F5A8E4B7C31}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Footprints International School
DefaultDirName={autopf}\KhmerPDF Editor
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=KhmerPDF-Setup-{#AppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Per-user install by default (no admin needed); the user can choose all users.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "openwith"; Description: "Add KhmerPDF Editor to ""Open with"" for PDF files"; GroupDescription: "Integration:"
Name: "combinemenu"; Description: "Add ""Combine into PDF"" and ""Reduce file size"" to the right-click menu of PDF files and pictures"; GroupDescription: "Integration:"

[Files]
Source: "..\dist\KhmerPDF\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; Registers in "Open with" without taking over the user's default PDF app.
Root: HKA; Subkey: "Software\Classes\KhmerPDF.Document"; ValueType: string; ValueData: "PDF Document"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\KhmerPDF.Document\DefaultIcon"; ValueType: string; ValueData: "{app}\{#AppExe},0"; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\KhmerPDF.Document\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "KhmerPDF.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: openwith

; Right-click PDF files and pictures → Combine into PDF. Explorer starts one copy per selected file;
; the app gathers them into one Combine window.
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
; Right-click PDF files → Reduce file size: a small window saves a smaller copy next to each.
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Reduce"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Reduce file size"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Reduce"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Reduce"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\KhmerPDF.Reduce\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --reduce ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpg\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpg\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpg\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpg\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpeg\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpeg\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpeg\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jpeg\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jfif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jfif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jfif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.jfif\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.png\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.png\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.png\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.png\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.bmp\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.bmp\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.bmp\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.bmp\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gif\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tif\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tif\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tiff\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tiff\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tiff\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.tiff\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.webp\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Combine into PDF"; Flags: uninsdeletekey; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.webp\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.webp\shell\KhmerPDF.Combine"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: combinemenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.webp\shell\KhmerPDF.Combine\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" --combine ""%1"""; Tasks: combinemenu

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
