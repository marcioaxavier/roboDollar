param(
  [string]$TargetDevice = $env:LAYOUT_MON_DEVICE,      # ex.: DISPLAY6
  [string]$ForceBounds  = $env:LAYOUT_MON_FORCE_BOUNDS,# "X,Y,W,H"
  [int]$Width1 = 720, [int]$Width2 = 720, [int]$Gap = 8,
  [int]$WatchdogSec = 120
)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;

public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
public static class U {
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr hWnd, int X, int Y, int nWidth, int nHeight, bool bRepaint);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();

  public static readonly IntPtr HWND_TOP = IntPtr.Zero;
  public const uint SWP_SHOWWINDOW = 0x0040;
  public const int  SW_SHOW=5, SW_RESTORE=9, SW_SHOWNA=8;
  public const int  WM_SYSCOMMAND = 0x0112, SC_RESTORE = 0xF120;
}
'@

[U]::SetProcessDPIAware() | Out-Null

function Find-WindowLike([string]$pattern){
  $ret = $null
  [U]::EnumWindows({ param($h,$l)
    if(-not [U]::IsWindowVisible($h)) { return $true }
    $sb = New-Object System.Text.StringBuilder 512
    [void][U]::GetWindowText($h,$sb,$sb.Capacity+1)
    $t = $sb.ToString()
    if($t -like $pattern){ Set-Variable -Scope Script -Name ret -Value $h; return $false }
    return $true
  }, [IntPtr]::Zero) | Out-Null
  return $ret
}

function Restore-Window([IntPtr]$h){
  if($h -eq [IntPtr]::Zero){ return }
  [U]::ShowWindow($h,[U]::SW_SHOWNA)   | Out-Null
  [U]::ShowWindowAsync($h,[U]::SW_RESTORE) | Out-Null
  [U]::SendMessage($h,[U]::WM_SYSCOMMAND,[IntPtr][U]::SC_RESTORE,[IntPtr]::Zero) | Out-Null
  Start-Sleep -Milliseconds 120
}

function Place-Handle([IntPtr]$h, [int]$X,[int]$Y,[int]$W,[int]$H){
  if($h -eq [IntPtr]::Zero){ return $false }
  Restore-Window $h
  [U]::SetWindowPos($h,[U]::HWND_TOP,$X+7,$Y+7,$W,$H,[U]::SWP_SHOWWINDOW) | Out-Null
  [U]::MoveWindow($h,$X,$Y,$W,$H,$true) | Out-Null
  return $true
}

# ====== Escolha do monitor ======
$X=0;$Y=0;$W=0;$H=0;$picked=$false
if($ForceBounds -and $ForceBounds -match '^\s*\d+,\d+,\d+,\d+\s*$'){
  $p=$ForceBounds.Split(','); $X=[int]$p[0]; $Y=[int]$p[1]; $W=[int]$p[2]; $H=[int]$p[3]; $picked=$true
}
if(-not $picked -and $TargetDevice){
  $scr = [System.Windows.Forms.Screen]::AllScreens | Where-Object { $_.DeviceName -like "*$TargetDevice*" } | Select-Object -First 1
  if($scr){ $b=$scr.Bounds; $X=$b.X; $Y=$b.Y; $W=$b.Width; $H=$b.Height; $picked=$true }
}
if(-not $picked){
  $b = ([System.Windows.Forms.Screen]::AllScreens | Sort-Object {$_.Bounds.X} -Descending | Select-Object -First 1).Bounds
  $X=$b.X; $Y=$b.Y; $W=$b.Width; $H=$b.Height
}
Write-Host ("[layout] Monitor: X={0} Y={1} W={2} H={3}" -f $X,$Y,$W,$H)

# ====== Grid 3x2 (como no seu print)
$col1 = $Width1; $col2 = $Width2; $col3 = $W - $col1 - $col2 - 2*$Gap
$row1 = [int]($H/2) - [int]($Gap/2); $row2 = $H - $row1 - $Gap
$R = @{
  top_left     = @{X=$X;                       Y=$Y;                W=$col1; H=$row1}
  top_mid      = @{X=$X+$col1+$Gap;            Y=$Y;                W=$col2; H=$row1}
  top_right    = @{X=$X+$col1+$Gap+$col2+$Gap; Y=$Y;                W=$col3; H=$row1}
  bot_left     = @{X=$X;                       Y=$Y+$row1+$Gap;     W=$col1; H=$row2}
  bot_mid      = @{X=$X+$col1+$Gap;            Y=$Y+$row1+$Gap;     W=$col2; H=$row2}
  bot_right    = @{X=$X+$col1+$Gap+$col2+$Gap; Y=$Y+$row1+$Gap;     W=$col3; H=$row2}
}

# ====== Padrões de janela (títulos). Pode adicionar variações se precisar.
$p_console  = @('Robo Pivos * CLEAN *','Robo Pivos — CLEAN *','Robo Pivos - CLEAN *')
$p_pivos    = @('PIVOS_MULTI*')
$p_exec     = @('EXEC_SUPERDOM*')
$p_clean    = @('CLEAN_DOLPRO*')
$p_context  = @('CONTEXT_ENGINE*','[context]*')
$p_painel   = @('Painel — RoboMiniDolar (RT)*','Painel - RoboMiniDolar (RT)*','PAINEL_RT*')

function Apply-Once(){
  $ok_all = $true
  $placed = $false; foreach($pat in $p_console){ $h=Find-WindowLike $pat; if($h){ if(Place-Handle $h $R.top_left.X  $R.top_left.Y  $R.top_left.W  $R.top_left.H){ $placed=$true; break } } }
  if(-not $placed){ Write-Host "[WARN] Console do .bat nao encontrado"; $ok_all=$false }

  $placed = $false; foreach($pat in $p_pivos){   $h=Find-WindowLike $pat; if($h){ if(Place-Handle $h $R.top_mid.X   $R.top_mid.Y   $R.top_mid.W   $R.top_mid.H){ $placed=$true; break } } }
  if(-not $placed){ Write-Host "[WARN] PIVOS_MULTI nao encontrado"; $ok_all=$false }

  $placed = $false; foreach($pat in $p_exec){    $h=Find-WindowLike $pat; if($h){ if(Place-Handle $h $R.top_right.X $R.top_right.Y $R.top_right.W $R.top_right.H){ $placed=$true; break } } }
  if(-not $placed){ Write-Host "[WARN] EXEC_SUPERDOM nao encontrado"; $ok_all=$false }

  $placed = $false; foreach($pat in $p_clean){   $h=Find-WindowLike $pat; if($h){ if(Place-Handle $h $R.bot_left.X  $R.bot_left.Y  $R.bot_left.W  $R.bot_left.H){ $placed=$true; break } } }
  if(-not $placed){ Write-Host "[WARN] CLEAN_DOLPRO nao encontrado"; $ok_all=$false }

  $placed = $false; foreach($pat in $p_context){ $h=Find-WindowLike $pat; if($h){ if(Place-Handle $h $R.bot_mid.X   $R.bot_mid.Y   $R.bot_mid.W   $R.bot_mid.H){ $placed=$true; break } } }
  if(-not $placed){ Write-Host "[WARN] CONTEXT_ENGINE nao encontrado"; $ok_all=$false }

  $placed = $false; foreach($pat in $p_painel){  $h=Find-WindowLike $pat; if($h){ if(Place-Handle $h $R.bot_right.X $R.bot_right.Y $R.bot_right.W $R.bot_right.H){ $placed=$true; break } } }
  if(-not $placed){ Write-Host "[WARN] Painel nao encontrado"; $ok_all=$false }

  return $ok_all
}

# Primeira aplicação + watchdog
$deadline = (Get-Date).AddSeconds($WatchdogSec)
do {
  $ok = Apply-Once
  Start-Sleep -Milliseconds 900
} while((Get-Date) -lt $deadline)
Write-Host "[OK] layout_apply.ps1 finalizado"
