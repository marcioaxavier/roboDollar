$cur = (Get-Date).Date.AddDays(-1)
while ($dates.Count -lt 10) {
    if (($cur.DayOfWeek -ne 'Saturday') -and ($cur.DayOfWeek -ne 'Sunday')) { $dates += $cur }
    $cur = $cur.AddDays(-1)
}
$dates = $dates | Sort-Object
foreach ($d in $dates) {
    $dstr = $d.ToString("yyyy-MM-dd")
    Start-Process -WindowStyle Minimized -FilePath $py -ArgumentList @($follow,'--date',$dstr) -Wait
}
