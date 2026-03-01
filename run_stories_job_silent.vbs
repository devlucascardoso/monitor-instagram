' Launches run_stories_job.ps1 without showing a console window.
Option Explicit

Dim shell, fso, scriptDir, target, args, i
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
target = """" & scriptDir & "\run_stories_job.ps1"""

args = ""
For i = 0 To WScript.Arguments.Count - 1
    args = args & " """ & WScript.Arguments(i) & """"
Next

shell.Run "powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & target & args, 0, False
