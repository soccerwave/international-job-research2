$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = (Get-Command python.exe -ErrorAction Stop).Source
$names = @('LOCAL_INBOX_R2_ENDPOINT','LOCAL_INBOX_ACCESS_KEY_ID','LOCAL_INBOX_SECRET_ACCESS_KEY','LOCAL_INBOX_BUCKET','R2_BUCKET')
foreach ($name in $names) {
    $value = [Environment]::GetEnvironmentVariable($name, 'Process')
    if (-not $value) { $value = [Environment]::GetEnvironmentVariable($name, 'User') }
    if (-not $value) { throw "Missing $name in current user environment" }
    [Environment]::SetEnvironmentVariable($name, $value, 'User')
}
$action = New-ScheduledTaskAction -Execute $python -Argument '-m scripts.run_local_daily' -WorkingDirectory $root
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$logon = New-ScheduledTaskTrigger -AtLogOn -User $user
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 30)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 12)
Register-ScheduledTask -TaskName 'AcademicLocalCollector' -Action $action -Trigger @($logon,$repeat) -Principal $principal -Settings $settings -Force | Out-Null
Write-Output 'AcademicLocalCollector registered. User must be logged in for browser collection.'
