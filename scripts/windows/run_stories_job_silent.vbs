' Launches run_stories_job.ps1 without showing a console window.
Option Explicit

Dim shell, fso, scriptDir, scriptsDir, projectRoot, target, args, i, hasProjectRoot
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
scriptsDir = fso.GetParentFolderName(scriptDir) ' ...\scripts
projectRoot = fso.GetParentFolderName(scriptsDir) ' repo root
target = """" & projectRoot & "\run_stories_job.ps1"""

args = ""
hasProjectRoot = False
For i = 0 To WScript.Arguments.Count - 1
    If LCase(WScript.Arguments(i)) = "-projectroot" Then
        hasProjectRoot = True
    End If
    args = args & " """ & WScript.Arguments(i) & """"
Next

If Not hasProjectRoot Then
    args = " -ProjectRoot """ & projectRoot & """" & args
End If

shell.Run "powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & target & args, 0, False
