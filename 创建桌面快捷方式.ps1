$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "雨课堂学习待办.lnk"
$VbsPath = Join-Path $ProjectDir "启动雨课堂待办.vbs"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = "`"$VbsPath`""
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = "长江雨课堂学习待办看板（自动同步、课程进度、自动打勾与自定义任务）"
$EdgeCandidates = @(
    "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
)
foreach ($cand in $EdgeCandidates) {
    if (Test-Path $cand) {
        $Shortcut.IconLocation = "$cand,0"
        break
    }
}
$Shortcut.Save()
Write-Output "已创建桌面快捷方式：$ShortcutPath"
