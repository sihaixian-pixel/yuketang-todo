Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = dir
pyw = fso.BuildPath(dir, ".venv\Scripts\pythonw.exe")
If fso.FileExists(pyw) Then
    shell.Run """" & pyw & """ -m yuketang_todo.cli serve", 0, False
Else
    shell.Run "uv run yuketang-todo serve", 0, False
End If
