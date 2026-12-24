$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "雨课堂学习待办.lnk"
$VbsPath = Join-Path $ProjectDir "启动雨课堂待办.vbs"
$IconPath = Join-Path $ProjectDir "assets\app.ico"
$ExePath = Join-Path $ProjectDir "dist\雨课堂学习待办\雨课堂学习待办.exe"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
if (Test-Path $ExePath) {
    $Shortcut.TargetPath = $ExePath
    $Shortcut.WorkingDirectory = Split-Path -Parent $ExePath
    $Shortcut.IconLocation = "$ExePath,0"
} else {
    $Shortcut.TargetPath = "wscript.exe"
    $Shortcut.Arguments = "`"$VbsPath`""
    $Shortcut.WorkingDirectory = $ProjectDir
    if (Test-Path $IconPath) {
        $Shortcut.IconLocation = "$IconPath,0"
    }
}
$Shortcut.Description = "长江雨课堂学习待办看板（自动同步、课程进度、自动打勾与自定义任务）"
$Shortcut.Save()
Write-Output "已创建桌面快捷方式：$ShortcutPath"
