' 작업 스케줄러가 콘솔 창을 만들지 않게 하는 런처.
'
' 왜 필요한가 (2026-09-12 실측): 작업 스케줄러가 InteractiveToken 으로 콘솔 앱을 띄우면
' Windows 가 기본 터미널 위임(DefTerm)으로 호스트를 붙인다. 기본 터미널이 Windows Terminal 이면
' `-WindowStyle Hidden` 이 무시되고 **데스크탑에 터미널 창이 그대로 뜬다**(WindowsTerminal.exe +
' OpenConsole.exe 가 svchost DefTerm 브로커 자식으로 생성되는 것으로 확인). 서버가 죽고 1분 트리거가
' 다시 띄울 때마다 창이 떴다 꺼졌다 반복한다.
'
' wscript.exe 는 GUI 서브시스템이라 콘솔이 아예 안 붙고, WshShell.Run 의 두 번째 인자 0 이
' STARTUPINFO 에 SW_HIDE 로 실려 자식 콘솔이 처음부터 숨은 상태로 만들어진다.
' 세 번째 인자 True(대기)는 필수다 — 이 프로세스가 살아 있어야 작업 스케줄러가 '실행 중' 으로 보고
' MultipleInstancesPolicy=IgnoreNew 가 중복 실행을 막는다. False 로 두면 즉시 종료로 보여
' 1분마다 서버를 중복 기동한다.
Option Explicit
Dim shell, i, cmd, rc
If WScript.Arguments.Count < 1 Then WScript.Quit 2
cmd = Quoted(WScript.Arguments(0))
For i = 1 To WScript.Arguments.Count - 1
  cmd = cmd & " " & Quoted(WScript.Arguments(i))
Next
Set shell = CreateObject("WScript.Shell")
rc = shell.Run(cmd, 0, True)
WScript.Quit rc

Function Quoted(s)
  If InStr(s, " ") > 0 And Left(s, 1) <> """" Then
    Quoted = """" & s & """"
  Else
    Quoted = s
  End If
End Function
