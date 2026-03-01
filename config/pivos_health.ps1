$ok = Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python' -and $_.CommandLine -match 'ROBO_pivos_multi\.py' }
if(-not $ok){ Write-Host '[ERRO] ROBO_pivos_multi.py NAO INICIOU via launcher.' } else { Write-Host '[OK] ROBO_pivos_multi em execucao.' }
