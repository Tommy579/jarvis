; =======================================================
;   JARVIS 2.0 - Script d'installation Inno Setup
;   Cible : Windows 10 / 11 (x64)
;   Editeur : Tommy579
; =======================================================

[Setup]
AppId={{A35B916F-272A-4F35-983C-B97419C152F9}
AppName=JARVIS
AppVersion=2.0.2
AppVerName=JARVIS 2.0.2
AppPublisher=Tommy579
AppPublisherURL=https://github.com/Tommy579/jarvis
DefaultDirName={autopf}\JARVIS
DefaultGroupName=JARVIS
AllowNoIcons=yes
OutputDir=dist\installer
OutputBaseFilename=JARVIS-Setup-2.0.2
SetupIconFile=jarvis_icon.ico
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le &Bureau"; GroupDescription: "Raccourcis supplémentaires:"; Flags: checkedonce
Name: "taskbaricon"; Description: "Épingler à la &Barre des tâches"; GroupDescription: "Raccourcis supplémentaires:"; Flags: checkedonce

[Files]
Source: "dist\JARVIS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\JARVIS"; Filename: "{app}\jarvis.exe"; IconFilename: "{app}\jarvis_icon.ico"
Name: "{group}\Désinstaller JARVIS"; Filename: "{uninstallexe}"
Name: "{autodesktop}\JARVIS"; Filename: "{app}\jarvis.exe"; IconFilename: "{app}\jarvis_icon.ico"; Tasks: desktopicon
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar\JARVIS.lnk"; Filename: "{app}\jarvis.exe"; IconFilename: "{app}\jarvis_icon.ico"; Tasks: taskbaricon

[Run]
Filename: "{app}\jarvis.exe"; Description: "Lancer JARVIS maintenant"; Flags: nowait postinstall skipifsilent

[Code]
var
  ApiKeyPage: TWizardPage;
  GeminiEdit: TEdit;
  OpenRouterEdit: TEdit;

procedure InitializeWizard;
var
  LabelText: TNewStaticText;
  GeminiLabel: TNewStaticText;
  OpenRouterLabel: TNewStaticText;
begin
  ApiKeyPage := CreateCustomPage(wpSelectDir, 'Configuration des clés API', 'Veuillez renseigner au moins une clé API pour permettre à JARVIS de fonctionner.');

  LabelText := TNewStaticText.Create(ApiKeyPage);
  LabelText.Parent := ApiKeyPage.Surface;
  LabelText.Caption := 'JARVIS nécessite au moins une clé API active (Google Gemini ou OpenRouter) pour initialiser ses modèles.';
  LabelText.Left := ScaleX(0);
  LabelText.Top := ScaleY(0);
  LabelText.Width := ScaleX(410);
  LabelText.Height := ScaleY(30);

  GeminiLabel := TNewStaticText.Create(ApiKeyPage);
  GeminiLabel.Parent := ApiKeyPage.Surface;
  GeminiLabel.Caption := 'Clé Google Gemini (optionnel si OpenRouter renseigné) :';
  GeminiLabel.Left := ScaleX(0);
  GeminiLabel.Top := ScaleY(45);
  GeminiLabel.Width := ScaleX(410);
  GeminiLabel.Height := ScaleY(15);

  GeminiEdit := TEdit.Create(ApiKeyPage);
  GeminiEdit.Parent := ApiKeyPage.Surface;
  GeminiEdit.Left := ScaleX(0);
  GeminiEdit.Top := ScaleY(65);
  GeminiEdit.Width := ScaleX(410);
  GeminiEdit.Height := ScaleY(25);
  GeminiEdit.PasswordChar := '*';

  OpenRouterLabel := TNewStaticText.Create(ApiKeyPage);
  OpenRouterLabel.Parent := ApiKeyPage.Surface;
  OpenRouterLabel.Caption := 'Clé OpenRouter (optionnel si Gemini renseigné) :';
  OpenRouterLabel.Left := ScaleX(0);
  OpenRouterLabel.Top := ScaleY(105);
  OpenRouterLabel.Width := ScaleX(410);
  OpenRouterLabel.Height := ScaleY(15);

  OpenRouterEdit := TEdit.Create(ApiKeyPage);
  OpenRouterEdit.Parent := ApiKeyPage.Surface;
  OpenRouterEdit.Left := ScaleX(0);
  OpenRouterEdit.Top := ScaleY(125);
  OpenRouterEdit.Width := ScaleX(410);
  OpenRouterEdit.Height := ScaleY(25);
  OpenRouterEdit.PasswordChar := '*';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = ApiKeyPage.ID then
  begin
    if (Trim(GeminiEdit.Text) = '') and (Trim(OpenRouterEdit.Text) = '') then
    begin
      SuppressibleMsgBox('Vous devez saisir au moins une clé API (Google Gemini ou OpenRouter) pour continuer l''installation.', mbError, MB_OK, IDOK);
      Result := False;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  EnvContent: String;
  EnvPath: String;
begin
  if CurStep = ssPostInstall then
  begin
    EnvPath := ExpandConstant('{app}\.env');
    EnvContent := '# JARVIS Configuration - Genere par l''installateur Inno Setup' + #13#10;
    if Trim(GeminiEdit.Text) <> '' then
      EnvContent := EnvContent + 'GEMINI_API_KEY=' + Trim(GeminiEdit.Text) + #13#10;
    if Trim(OpenRouterEdit.Text) <> '' then
      EnvContent := EnvContent + 'OPENROUTER_API_KEY=' + Trim(OpenRouterEdit.Text) + #13#10;
    
    SaveStringToFile(EnvPath, EnvContent, False);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if SuppressibleMsgBox('Souhaitez-vous également supprimer les données, configurations et bases de données locales de JARVIS (%APPDATA%\JARVIS) ?', mbConfirmation, MB_YESNO, IDYES) = IDYES then
    begin
      DelTree(ExpandConstant('{userappdata}\JARVIS'), True, True, True);
    end;
  end;
end;
