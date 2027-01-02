' Launches powershell.exe hidden (SW_HIDE = 0 before console creation)
' while forwarding all CLI arguments intact and returning powershell.exe's exit code.
Option Explicit

Function QuoteWinArg(ByVal s)
    Dim i, ch, bsCount, res, needsQuote
    If Len(s) = 0 Then
        QuoteWinArg = """"""
        Exit Function
    End If
    needsQuote = False
    For i = 1 To Len(s)
        ch = Mid(s, i, 1)
        If ch = " " Or ch = vbTab Or ch = """" Then
            needsQuote = True
            Exit For
        End If
    Next
    If Not needsQuote Then
        QuoteWinArg = s
        Exit Function
    End If
    res = """"
    bsCount = 0
    For i = 1 To Len(s)
        ch = Mid(s, i, 1)
        If ch = "\" Then
            bsCount = bsCount + 1
        ElseIf ch = """" Then
            res = res & String(bsCount * 2, "\") & "\"""
            bsCount = 0
        Else
            If bsCount > 0 Then
                res = res & String(bsCount, "\")
                bsCount = 0
            End If
            res = res & ch
        End If
    Next
    If bsCount > 0 Then
        res = res & String(bsCount * 2, "\")
    End If
    res = res & """"
    QuoteWinArg = res
End Function

Dim sh, i, cmd, rc
Set sh = CreateObject("WScript.Shell")
cmd = "powershell.exe"
For i = 0 To WScript.Arguments.Count - 1
    cmd = cmd & " " & QuoteWinArg(WScript.Arguments(i))
Next

rc = sh.Run(cmd, 0, True)
WScript.Quit rc
