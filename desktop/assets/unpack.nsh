; 앱 묶음 풀기(D875) - electron-builder 의 extractUsing7za 를 갈음한다. installer.nsh 의 customCheckAppRunning 이 그 매크로를 걷고 이 파일을 싣는다.
;
; 상류 고지: 뒤쪽의 복사 고리(CopyFiles 부터 마지막 수단인 Nsis7z::Extract 까지)는 electron-builder(https://github.com/electron-userland/electron-builder, 태그
; electron-builder@26.17.0, 커밋 5cdf0178759fa9619e47e5a0b3c203e2961b2411)의 packages/app-builder-lib/templates/nsis/include/extractAppPackage.nsh 에 있는
; extractUsing7za 에서 옮겼다. MIT License, Copyright (c) 2015 Loopline Systems. 수정: 임시 폴더 대신 설치 폴더 안에 풀고, 이름을 바꿔 옮기지 못한 것만 이 고리로
; 복사하며, LogicLib 의 고리로 다시 썼다. 라이선스 전문과 출처는 THIRD_PARTY_LICENSES.md, 고지는 NOTICE 에 있다.
;
; 상류는 임시 폴더에 푼 뒤 설치 폴더로 복사한다. 파일 6,600개를 두 번 쓰는 셈이라 설치 시간의 절반이 그 복사였다(0.7.4: 풀기 13초, 복사 27초). 여기서는 설치 폴더 안의 새
; 폴더에 풀고 맨 위의 이름만 바꿔 제자리에 놓는다 - 같은 볼륨이라 파일을 다시 쓰지 않고, 디스크도 두 배로 쓰지 않는다. 임시 폴더의 권한이 따라오지도 않는다.
; - 같은 이름이 이미 있으면(옛 제거기가 돌지 못한 갱신, /D= 로 고른 폴더) 지우지 않는다. 상류처럼 그 위에 복사한다
; - 바이러스 검사가 막 쓴 파일을 잠깐 쥐면 이름을 바꾸지 못한다. 조금 쉬며 다시 해 보고, 그래도 안 되면 복사한다
; - 도중에 끊긴 설치가 남긴 풀기 폴더는 다음 설치가 먼저 걷는다
; - Nsis7z 는 실패를 알리지 않는다. 디스크가 차거나 메모리가 모자라 도중에 그쳐도 조용하다. 묶음의 맨 끝 파일이 지시서이므로(app-archive.cjs) 그것이 없으면 그친 것이다 -
;   반쪽 앱을 남기고 끝났다고 하지 않고 알리고 멈춘다. 내용이 손상된 설치 파일은 여기까지 오지 않는다(NSIS 가 켤 때 제 CRC 를 잰다)
!macro extractUsing7za FILE
  Push $OUTDIR
  RMDir /r "$INSTDIR\${NABLA_UNPACKING}"
  CreateDirectory "$INSTDIR\${NABLA_UNPACKING}"
  SetOutPath "$INSTDIR\${NABLA_UNPACKING}"
  ClearErrors
  Nsis7z::Extract "${FILE}"
  Pop $R0
  SetOutPath $R0
  ${ifNot} ${FileExists} "$R0\${NABLA_UNPACKING}\resources\finish.json"
    MessageBox MB_OK|MB_ICONEXCLAMATION "${PRODUCT_NAME} could not be unpacked.$\r$\nMake sure this drive has free space, then run the installer again." /SD IDOK
    DetailPrint `The app package could not be unpacked.`
    RMDir /r "$R0\${NABLA_UNPACKING}"
    SetErrorLevel 2
    Quit
  ${endif}

  StrCpy $R4 0
  FindFirst $R1 $R2 "$R0\${NABLA_UNPACKING}\*"
  ${doWhile} $R2 != ""
    ${if} $R2 != "."
    ${andIf} $R2 != ".."
      StrCpy $R3 0
      ${do}
        ${if} ${FileExists} "$R0\$R2"
        ${orIf} $R3 >= 20
          IntOp $R4 $R4 + 1
          ${exitDo}
        ${endif}
        ClearErrors
        Rename "$R0\${NABLA_UNPACKING}\$R2" "$R0\$R2"
        ${ifNot} ${Errors}
          ${exitDo}
        ${endif}
        IntOp $R3 $R3 + 1
        Sleep 100
      ${loop}
    ${endif}
    FindNext $R1 $R2
  ${loop}
  FindClose $R1

  ${if} $R4 > 0
    DetailPrint `$R4 entries could not be moved into place; copying them.`
    StrCpy $R1 0
    ${do}
      IntOp $R1 $R1 + 1
      ClearErrors
      CopyFiles /SILENT "$R0\${NABLA_UNPACKING}\*" $R0
      ${ifNot} ${Errors}
        ${exitDo}
      ${endif}
      DetailPrint `Can't modify "${PRODUCT_NAME}"'s files.`
      ${if} $R1 >= 5
        ${ifNot} ${Cmd} `MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(appCannotBeClosed)" /SD IDRETRY IDRETRY`
          Quit
        ${endif}
        SetOutPath $R0
        Nsis7z::Extract "${FILE}"
        ${exitDo}
      ${endif}
      Sleep 1000
    ${loop}
  ${endif}
  SetOutPath $R0
  RMDir /r "$R0\${NABLA_UNPACKING}"
  ClearErrors
!macroend
