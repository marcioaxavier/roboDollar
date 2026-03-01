$ErrorActionPreference='SilentlyContinue'
Add-Type -Namespace Native -Name P -MemberDefinition '[DllImport("kernel32.dll")]public static extern uint SetThreadExecutionState(uint esFlags);'
Add-Type -Namespace Native -Name Kbd -MemberDefinition '[DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, System.IntPtr dwExtraInfo);'
$ES_CONTINUOUS=0x80000000; $ES_SYSTEM_REQUIRED=0x00000001; $ES_DISPLAY_REQUIRED=0x00000002; $ES_AWAYMODE_REQUIRED=0x00000040
$VK_F24=0x87; $KEYUP=0x0002
function Is-RoboRunning { $procs = Get-CimInstance Win32_Process -Filter 'Name=''python.exe'' OR Name=''pythonw.exe''' ; if(-not $procs){ return $false } foreach($p in $procs){ $cmd = $p.CommandLine; if($cmd -match 'DOLPRO_clean\.py' -or $cmd -match 'superdom(_exec)?\.py' -or $cmd -match 'ROBO_pivos_multi\.py' -or $cmd -match 'simulador_follow_from_clean\.py' -or $cmd -match 'context_engine\.py' -or $cmd -match 'bt_context_router\.py'){ return $true } } return $false }
try { while(Is-RoboRunning){ [Native.P]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED -bor $ES_DISPLAY_REQUIRED -bor $ES_AWAYMODE_REQUIRED) | Out-Null; [Native.Kbd]::keybd_event([byte]$VK_F24, 0, 0, [IntPtr]::Zero); [Native.Kbd]::keybd_event([byte]$VK_F24, 0, $KEYUP, [IntPtr]::Zero); Start-Sleep -Seconds 45 } } finally {}
