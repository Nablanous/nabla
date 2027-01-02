; 설치 프로그램의 두 걸음 - 앱 묶음 풀기와 설치 마무리 - 만 떼어 돌리는 작은 실행 파일(D875). installer-check.mjs 가 짓고 돌린다. 레지스트리 · 바로가기 · 설치 목록에는 닿지 않는다.
;
; 설치 파일의 스크립트(assets\installer.nsh)를 그대로 싣고 상류와 같은 차례로 부른다: 상류의 풀기 매크로가 있는 자리에서 customCheckAppRunning 이 그것을 우리 것으로 바꾸고, 풀고,
; customInstall 이 마무리한다. Nsis7z 는 압축 방식을 몰라도 조용히 지나가므로, 그 판이 이 묶음을 정말 푸는지는 풀어 봐야 안다.
; 정의: OUT(지을 실행 파일) · ARCHIVE(앱 묶음) · PLUGINS(Nsis7z 가 든 폴더) · TEMPLATES(app-builder-lib 의 templates\nsis) · ASSETS(desktop\assets) · DEST(풀 폴더)
Unicode true
Name "unpack-check"
OutFile "${OUT}"
RequestExecutionLevel user
SilentInstall silent
SetCompress off
!addplugindir /x86-unicode "${PLUGINS}"
!addincludedir "${TEMPLATES}\include"
!define PRODUCT_NAME "unpack-check"
!define /ifndef SYSTYPE_PTR p
!include "LogicLib.nsh"
LoadLanguageFile "${NSISDIR}\Contrib\Language files\English.nlf"
LangString appCannotBeClosed ${LANG_ENGLISH} "unpack-check cannot write its files."
LangString uninstallFailed ${LANG_ENGLISH} "not used here"
!include "${ASSETS}\installer.nsh"

; 앱이 떠 있는지 재는 줄들은 제 프로세스의 이름만 읽는다 - 이 PC 의 프로세스를 찾거나 끝내지 않는다
!macroundef closeAppForInstall
!macro closeAppForInstall
!macroend
!macro IS_POWERSHELL_AVAILABLE
!macroend
; 상류의 이 매크로도 customCheckAppRunning 이 우리 것으로 바꾼다 - 여기서는 부르지 않으므로 바꿀 자리만 둔다
!macro FIND_PROCESS _FILE _RETURN
!macroend
!macro _CHECK_APP_RUNNING
  ${GetProcessInfo} 0 $pid $1 $2 $3 $4
!macroend
!macro extractUsing7za FILE
  !error "installer.nsh did not replace the unpacking step"
!macroend

!macro WriteElapsed NAME
  System::Call 'kernel32::GetTickCount()i.R9'
  IntOp $R9 $R9 - $R8
  FileOpen $R8 "$EXEPATH.${NAME}" w
  FileWrite $R8 $R9
  FileClose $R8
!macroend

Section
  InitPluginsDir
  StrCpy $INSTDIR "${DEST}"
  !insertmacro customCheckAppRunning
  SetOutPath $INSTDIR
  File /oname=$PLUGINSDIR\app-64.7z "${ARCHIVE}"
  System::Call 'kernel32::GetTickCount()i.R8'
  !insertmacro extractUsing7za "$PLUGINSDIR\app-64.7z"
  !insertmacro WriteElapsed "unpack"
  System::Call 'kernel32::GetTickCount()i.R8'
  !insertmacro customInstall
  !insertmacro WriteElapsed "finish"
SectionEnd
