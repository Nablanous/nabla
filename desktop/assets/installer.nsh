; Nabla 설치 파일의 사용자 스크립트 - electron-builder 가 nsis.include(desktop/scripts/builder-config.cjs)로 싣는다.
;
; 상류 고지: customUnInstallCheck 의 실패 갈래 가운데 세 줄(MessageBox · SetErrorLevel 2 · Quit - 옛 제거기가 0 이 아닌 코드로 끝났으면 알리고
; 설치를 멈춘다)은 electron-builder(https://github.com/electron-userland/electron-builder, 태그 electron-builder@26.17.0, 커밋
; 5cdf0178759fa9619e47e5a0b3c203e2961b2411)의 packages/app-builder-lib/templates/nsis/include/installUtil.nsh 에 있는 handleUninstallResult 에서
; 옮겼다. MIT License, Copyright (c) 2015 Loopline Systems. 수정: MessageBox 줄에 `/SD IDOK` 를 더했다(2026-12-13 - NSIS 는 조용한 설치(/S)에서도
; /SD 가 없는 알림 창을 띄우고 기다린다. 물을 사람이 없는 갱신이 그 창에 멈추지 않고 실패 코드로 끝나게 한다). 나머지 두 줄은 그대로다. 판정의 순서 ·
; 알림 문구 · resources 걷기(옮겨 두기 · 다시 해 보기 · 멈춤)는 Nabla 가 썼다. customCheckAppRunning 의 끝 두 줄과 그 앞의 include · Var pid 는 같은 커밋의
; allowOnlyOneInstallerInstance.nsh 의 CHECK_APP_RUNNING 에서 그대로 옮겼고, closeAppForInstall 의 배너 글 바꾸기 네 줄(FindWindow 둘 · GetDlgItem · SendMessage)은
; 같은 커밋의 packages/app-builder-lib/templates/nsis/installSection.nsh 에서 옮겨 기다리는 동안의 글만 `Waiting for ${PRODUCT_NAME} to finish...` 로 바꾸고 끝나면
; `$(installing)` 으로 되돌렸다. 라이선스 전문과 출처는 THIRD_PARTY_LICENSES.md, 고지는 NOTICE 에 있다.
;
; 같은 allowOnlyOneInstallerInstance.nsh 의 FIND_PROCESS 에서 PowerShell 의 결과만 @() 로 감쌌다. Windows PowerShell 5.1 은
; CIM 객체 하나의 .Count 를 비워 두므로 처음 찾을 때도 종료 뒤에 다시 찾을 때도 하나 남은 프로세스를 놓친다.
; NSIS 는 매크로 안에서 매크로를 정의할 수 없다. customCheckAppRunning 이 이 파일을 다시 읽을 때는 FIND_PROCESS 만 정의한다.
!ifdef NABLA_REPLACE_FIND_PROCESS
!macro FIND_PROCESS _FILE _RETURN
  ${if} $IsPowerShellAvailable == 0
    nsExec::Exec `"$PowerShellPath" -NoProfile -NonInteractive -C "if (@(Get-CimInstance -ClassName Win32_Process | ? {$$_.Path -and $$_.Path.StartsWith('$INSTDIR', 'CurrentCultureIgnoreCase')}).Count -gt 0) { exit 0 } else { exit 1 }"`
    Pop ${_RETURN}
  ${else}
    !ifdef INSTALL_MODE_PER_ALL_USERS
      # exact match via findstr anchored to the start of each CSV line
      nsExec::Exec `"$CmdPath" /C tasklist /FI "IMAGENAME eq ${_FILE}" /FO CSV /NH | "$SYSDIR\findstr.exe" /B /I /C:"\"${_FILE}\""`
      Pop ${_RETURN}
    !else
      # find process owned by current user — anchored exact match
      nsExec::Exec `"$CmdPath" /C tasklist /FI "USERNAME eq %USERNAME%" /FI "IMAGENAME eq ${_FILE}" /FO CSV /NH | "$SYSDIR\findstr.exe" /B /I /C:"\"${_FILE}\""`
      Pop ${_RETURN}
    !endif
  ${endIf}
!macroend
!else
; 갱신 · 다시 설치는 옛 판의 제거기로 설치 폴더를 비운 뒤 새 판을 푼다(electron-builder 의 uninstallOldVersion). 그런데 제거 항목에 제거기가
; 적혀 있지 않거나 제거기를 띄우지 못하면 electron-builder 는 설치를 멈추지 않고 옛 판 위에 새 판을 덮어 푼다 - 옛 판에만 있던 파일이 그대로
; 남는다. 엔진 층(resources\engine)은 판마다 이름이 바뀌는 번들 조각을 싣고, 백엔드는 층의 파일이 매니페스트와 꼭 같아야 엔진을 띄우므로
; (chat_engine_supervisor 의 read_layer) Chat 이 시작을 거절했다(2026-12-11, 0.4.3 위에 풀린 0.4.10 - 0.4.3 의 조각 21개가 남았다). 앱 ·
; 파이썬 층에도 옛 판의 모듈과 패키지가 import 할 수 있는 채로 남는다.
;
; customUnInstallCheck 는 옛 제거기를 돌린 뒤의 판정(installUtil.nsh 의 handleUninstallResult)을 통째로 갈음하는 자리다. 그 판정이 하던 일은
; 그대로 한다 - 제거기가 0 이 아닌 코드로 끝났으면(옛 판을 되돌려 놓았다) 알리고 설치를 멈춘다. 설치를 이어 갈 때는 이 폴더에 앱이 깔려
; 있으면($appExe - electron-builder 도 이 값으로 앱이 있는지 잰다) 판마다 통째로 새로 푸는 resources 를 먼저 걷는다. 정상 갱신이면 제거기가
; 앱째 걷은 자리라 하는 일이 없고, 제거기가 돌지 못한 갈래에서만 옛 판의 파일을 걷어 정상 갱신과 같은 끝 상태가 된다. 처음 설치(/D= 로 고른
; 폴더도)는 앱이 없으니 그 폴더에 원래 있던 resources 에 닿지 않는다. 사용자 데이터는 설치 폴더 밖(%LOCALAPPDATA%\<dataFolder>)이라 닿지
; 않는다. electron-builder 가 그 판정을 바꾸면 desktop/test/installer.test.mjs 가 멈춘다 - 바뀐 판정을 읽고 여기를 맞춘다.
;
; 걷기는 제자리에서 지우지 않고 resources 를 설치 폴더 안의 새 이름으로 한 번에 옮긴 뒤 그 폴더를 지운다(2026-12-13). 제자리 RMDir /r 은 쓰이는
; 중인 파일(아직 끝나지 않은 엔진 · 백엔드 프로세스, 백신)을 만나면 지울 수 있는 것만 지우고 나머지를 남기는데, 예전에는 그 오류를 지우고 설치를
; 이어 가 남은 옛 조각 위에 새 판이 풀렸다. 폴더 옮기기는 되거나 안 되거나 둘 중 하나다 - 그 아래 파일을 누가 열어 두었거나 그 안을 작업 폴더로
; 쓰는 프로세스가 있으면 통째로 실패하고 아무것도 바꾸지 않는다. 걷었다고 보는 길은 둘뿐이다 - resources 가 그 자리에 없음이 분명하거나(속성 조회가
; "그런 파일 · 경로가 없다" 로 실패했다 - 정상 갱신에서 제거기가 이미 걷은 자리), 옮기기가 오류 없이 끝났다. ${FileExists} 의 거짓은 쓰지 않는다 -
; 조회 자체가 실패해도(권한 · 공유 위반) 거짓이라 있는 것을 없다고 읽는다. 그 밖에는 1초씩
; 쉬며 다시 해 보고(끝나는 프로세스가 파일을 놓을 틈), 다섯 번째에도 남으면 사람에게 닫고 다시 해 보라고 묻는다(Retry 는 처음부터 다시 센다).
; Cancel 이나 조용한 설치(/S - 물을 사람이 없다)는 위의 실패 갈래와 같은 코드(2)로 설치를 멈춘다. 이때 옛 판은 손대지 않은 그대로라 다시 띄울 수
; 있고, 업데이터가 넘긴 갱신이었으면 셸이 다음 기동에 설치되지 않았다고 알린다(main.js 의 reportPendingUpdate). 새 판은 resources 가 사라진 뒤에만
; 풀린다. 지우는 것은 옮기기가 성공한 그 폴더뿐이다($R2 는 옮긴 뒤에만 이름을 지닌다).
; 옮긴 폴더(nsXXXX.tmp)를 다 지우지 못하면 설치 폴더에 남겨 두고 이어 간다 - 그 아래의 실행 파일이 아직 돌고 있을 때가 그렇다(Windows 는
; 돌고 있는 실행 파일을 폴더째 옮기게는 두고 지우게는 두지 않는다). 남은 것은 층 밖이라 어느 층의 대조에도 들지 않고 다음 갱신의 제거기가 설치
; 폴더째 걷는다. 오류 깃발은 걷기가 끝난 뒤에만 지운다.
!macro customUnInstallCheck
  ${if} ${Errors}
    DetailPrint `The previous version's uninstaller did not run.`
  ${elseif} $R0 != 0
    MessageBox MB_OK|MB_ICONEXCLAMATION "$(uninstallFailed): $R0" /SD IDOK
    DetailPrint `The previous version's uninstaller failed with code $R0.`
    SetErrorLevel 2
    Quit
  ${endif}
  ${if} ${FileExists} "$appExe"
    DetailPrint `Removing the previous version's resources before installing.`
    Push $R1
    Push $R2
    Push $R3
    Push $R4
    StrCpy $R1 0
    ${do}
      StrCpy $R2 ""
      System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR\resources") i .R3 ? e'
      Pop $R4
      ${if} $R3 = -1
        ${if} $R4 = 2
        ${orIf} $R4 = 3
          ${exitDo}
        ${endif}
      ${endif}
      ClearErrors
      GetTempFileName $R2 "$INSTDIR"
      ${ifNot} ${Errors}
        Delete "$R2"
        ClearErrors
        Rename "$INSTDIR\resources" "$R2"
        ${ifNot} ${Errors}
          ${exitDo}
        ${endif}
      ${endif}
      StrCpy $R2 ""
      IntOp $R1 $R1 + 1
      ${if} $R1 < 5
        Sleep 1000
      ${else}
        DetailPrint `The previous version's resources are still in use.`
        ${ifNot} ${Silent}
        ${andIf} ${Cmd} `MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Some ${PRODUCT_NAME} files are still in use.$\r$\nClose ${PRODUCT_NAME}, then click Retry." /SD IDCANCEL IDRETRY`
          StrCpy $R1 0
        ${else}
          SetErrorLevel 2
          Quit
        ${endif}
      ${endif}
    ${loop}
    ${if} $R2 != ""
      RMDir /r "$R2"
      ${if} ${FileExists} "$R2"
        DetailPrint `Some of the previous version's files could not be deleted and stay in "$R2".`
      ${endif}
    ${endif}
    Pop $R4
    Pop $R3
    Pop $R2
    Pop $R1
  ${endif}
  ClearErrors
!macroend

; 앱 묶음은 unpack.nsh 가 푼다(D875). electron-builder 는 풀기를 갈음하는 자리를 주지 않는다 - 상류의 풀기 매크로가 정해진 뒤, 푸는 자리보다 앞에서 불리는 훅은 앱이 떠
; 있는지 재는 이것뿐이라 여기서 매크로를 바꿔 놓고 상류가 하던 일(두 줄)을 그대로 부른다. 제거기도 이 훅을 부르지만 풀 것이 없어 매크로가 없다. 훅을 정하면 상류가 그 판정에
; 쓰는 두 가지(getProcessInfo.nsh, $pid)를 더하지 않으므로 여기서 더한다. 상류가 바뀌면 desktop/test/installer.test.mjs 가 멈춘다.
!define NABLA_UNPACKING "unpacking.tmp"
!define NABLA_SCRIPTS "${__FILEDIR__}"
!include "getProcessInfo.nsh"
Var pid
; 손으로 연 설치 파일이 떠 있는 Nabla(0.7.12 이상)를 앱 안의 업데이트와 같은 차례로 닫는다(D903). 앱 안의 업데이트(${isUpdated})는 스스로 닫고,
; 옛 판은 `--close-for-install` 을 모르므로 0.7.12 이상에서만 부른다. 사람이 닫지 않기로 하면(코드 3) 설치를 멈추고, 그 밖에는 상류의 두 줄로 이어 간다.
!ifndef BUILD_UNINSTALLER
!macro closeAppForInstall
  Push $0
  Push $R0
  Push $R1
  Push $R2
  Push $R3
  Push $R4
  Push $R5
  Push $R9
  ${ifNot} ${isUpdated}
    ClearErrors
    GetDLLVersion "$INSTDIR\${APP_EXECUTABLE_FILENAME}" $R1 $R2
    ${ifNot} ${Errors}
      IntOp $R3 $R1 >> 16
      IntOp $R3 $R3 & 0xFFFF
      IntOp $R4 $R1 & 0xFFFF
      IntOp $R5 $R2 >> 16
      IntOp $R5 $R5 & 0xFFFF
      StrCpy $R1 0
      ${if} $R3 > 0
        StrCpy $R1 1
      ${elseif} $R4 > 7
        StrCpy $R1 1
      ${elseif} $R4 = 7
        ${if} $R5 >= 12
          StrCpy $R1 1
        ${endif}
      ${endif}
      ${if} $R1 = 1
        ${ifNot} ${Silent}
          FindWindow $0 "#32770" "" $hwndparent
          FindWindow $0 "#32770" "" $hwndparent $0
          GetDlgItem $0 $0 1000
          SendMessage $0 ${WM_SETTEXT} 0 "STR:Waiting for ${PRODUCT_NAME} to finish..."
        ${endif}
        StrCpy $R0 1
        ClearErrors
        ExecWait '"$INSTDIR\${APP_EXECUTABLE_FILENAME}" --close-for-install' $R0
        ${if} ${Errors}
          StrCpy $R0 1
        ${endif}
        ${ifNot} ${Silent}
          SendMessage $0 ${WM_SETTEXT} 0 "STR:$(installing)"
        ${endif}
        ${if} $R0 = 3
          Pop $R9
          Pop $R5
          Pop $R4
          Pop $R3
          Pop $R2
          Pop $R1
          Pop $R0
          Pop $0
          ClearErrors
          Quit
        ${endif}
      ${endif}
    ${endif}
  ${endif}
  Pop $R9
  Pop $R5
  Pop $R4
  Pop $R3
  Pop $R2
  Pop $R1
  Pop $R0
  Pop $0
  ClearErrors
!macroend
!endif

!macro customCheckAppRunning
  !ifndef NABLA_REPLACE_FIND_PROCESS
    !define NABLA_REPLACE_FIND_PROCESS
    !macroundef FIND_PROCESS
    !include "${NABLA_SCRIPTS}\installer.nsh"
  !endif
  !ifmacrodef extractUsing7za
    !macroundef extractUsing7za
    !include "${NABLA_SCRIPTS}\unpack.nsh"
  !endif
  !ifndef BUILD_UNINSTALLER
    !insertmacro closeAppForInstall
  !endif
  !insertmacro IS_POWERSHELL_AVAILABLE
  !insertmacro _CHECK_APP_RUNNING
!macroend

; 설치 마무리(D875) - 설치 파일이 싣지 않는 것(바이트코드 꾸러미, 미리 압축한 화면)을 이 PC 에서 만든다(resources\app\backend\install_finish.py). 실패하거나 끊겨도
; 설치는 끝난 것이다: 앱은 재료만으로 뜨고, 지시서(finish.json)가 남아 있으면 셸이 다음에 켤 때 다시 한다(desktop/src/finish.js). 그래서 결과를 묻지 않고 적기만 한다.
!macro customInstall
  DetailPrint `Finishing the installation.`
  nsExec::Exec /TIMEOUT=300000 `"$INSTDIR\resources\python\python.exe" -X utf8 -B "$INSTDIR\resources\app\backend\install_finish.py" finish "$INSTDIR\resources"`
  Pop $0
  ${if} $0 != 0
    DetailPrint `The installation is not finished yet ($0). ${PRODUCT_NAME} finishes it when it starts.`
  ${endif}
  ClearErrors
!macroend
!endif
