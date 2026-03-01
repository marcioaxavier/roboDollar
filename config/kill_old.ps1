$ErrorActionPreference='SilentlyContinue'
Get-CimInstance Win32_Process | Where-Object {
  $_.Name -match 'python' -and (
    $_.CommandLine -match 'ROBO_pivos_multi\.py' -or
    $_.CommandLine -match 'superdom(_exec)?\.py' -or
    $_.CommandLine -match 'context_engine\.py' -or
    $_.CommandLine -match 'replay_orchestrator\.py' -or
    $_.CommandLine -match 'clean_context\.py'
  )
} | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch {} }
