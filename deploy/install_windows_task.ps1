<#
.SYNOPSIS
  Runs Project Zogan at Windows startup and keeps it running (restart 10 s after any exit or crash).

.EXAMPLE
  # In an Administrator PowerShell, from the project folder:
  .\deploy\install_windows_task.ps1                  # camera from CAMERA_SOURCE in config\device.yaml
  .\deploy\install_windows_task.ps1 -Source 0 -DryRun      # a webcam; show what would be registered
  .\deploy\install_windows_task.ps1 -Uninstall

.NOTES
  A camera URL with a password goes in config\device.yaml (CAMERA_SOURCE), never in -Source: task arguments
  are readable by other users and tools. Output goes to logs\service.log. The task runs as the current user whether or not anyone is logged in.
  Also set the PC to never sleep when plugged in (Settings > System > Power), or detection stops.
#>
param(
    [string]$Source = "",
    [string]$TaskName = "ProjectZogan",
    [switch]$Uninstall,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root "venv\Scripts\python.exe"
$Log = Join-Path $Root "logs\service.log"

if ($Uninstall) {
    if ($DryRun) { Write-Output "Would remove scheduled task '$TaskName'."; return }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Removed scheduled task '$TaskName'."
    return
}
if ($Source -match "://[^/]*@") {
    throw "-Source contains a password. Put the URL in config\device.yaml as CAMERA_SOURCE and run without -Source."
}
$SourceArg = if ($Source) { " --source '$Source'" } else { "" }
if (-not (Test-Path $Python)) { throw "No virtual environment at $Python. Create it first (README, Quick start)." }

# The loop restarts the camera program after any exit: a crash, a lost camera or a clean stop.
# Before each start, a log over 10 MB moves to service.log.1 (replacing the previous one).
# shortcut: rotates only between runs, so one run lasting months still grows the log; move output into Python logging if that happens.
$Loop = "Set-Location '$Root'; New-Item -ItemType Directory -Force logs | Out-Null; " +
        "while (`$true) { if ((Test-Path '$Log') -and (Get-Item '$Log').Length -gt 10MB) { Move-Item -Force '$Log' '$Log.1' }; " +
        "& '$Python' -m zogan run --headless$SourceArg *>> '$Log'; Start-Sleep 10 }"
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $Root `
    -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command `"$Loop`""
$Trigger = New-ScheduledTaskTrigger -AtStartup
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited

if ($DryRun) {
    Write-Output "Task:    $TaskName (at startup, as $env:USERNAME, restarts forever)"
    Write-Output "Command: powershell.exe -Command $Loop"
    return
}
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
    -Principal $Principal -Description "Project Zogan elephant early warning" -Force | Out-Null
Write-Output "Registered '$TaskName'. It starts at the next boot; start it now with: Start-ScheduledTask $TaskName"
Write-Output "Log: $Log"
