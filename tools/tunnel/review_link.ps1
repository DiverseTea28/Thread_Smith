# Keeps the clothing review page and its Cloudflare tunnel running in the background (no windows).
# Started by "Start review link.bat". Stop it with "Stop review link.bat".
# The review tool is restarted if it stops; the tunnel is restarted if it stops (that gives a new link).
$ErrorActionPreference = 'Continue'
$tools = Split-Path $PSScriptRoot -Parent
$root  = Split-Path $tools -Parent
$data  = Join-Path $root 'Training data'
$py    = 'C:\ComfyUI-Easy-Install\ComfyUI-Easy-Install\python_embeded\python.exe'
if (-not (Test-Path $py)) { $py = 'py' }
$script = Join-Path $tools 'dataset\review_clothing.py'
$cf    = Join-Path $PSScriptRoot 'cloudflared.exe'
$tlog  = Join-Path $PSScriptRoot 'tunnel_log.txt'
$rlog  = Join-Path $PSScriptRoot 'review_log.txt'
$link  = Join-Path $PSScriptRoot 'LINK.txt'
$key   = Join-Path $data '_state\lan_key.txt'

function ReviewUp { try { Invoke-WebRequest 'http://127.0.0.1:8765/api/status' -UseBasicParsing -TimeoutSec 5 | Out-Null; $true } catch { $false } }

$tunnel = $null
while ($true) {
    if (-not (ReviewUp)) {
        $busy = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'review_clothing' }
        if (-not $busy) {
            Start-Process -FilePath $py -ArgumentList '-s', "`"$script`"", "`"$data`"", '--remote', '--no-open' `
                -WorkingDirectory $data -WindowStyle Hidden -RedirectStandardOutput $rlog -RedirectStandardError "$rlog.err"
        }
    }
    if (-not $tunnel -or $tunnel.HasExited) {
        Remove-Item $tlog -ErrorAction SilentlyContinue
        $tunnel = Start-Process -FilePath $cf -ArgumentList 'tunnel', '--no-autoupdate', '--url', 'http://127.0.0.1:8765', '--logfile', "`"$tlog`"" `
            -WindowStyle Hidden -PassThru
        foreach ($i in 1..30) {
            Start-Sleep 2
            if (Test-Path $tlog) {
                $m = Select-String -Path $tlog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
                if ($m) {
                    $k = if (Test-Path $key) { (Get-Content $key).Trim() } else { '' }
                    "$($m.Matches[0].Value)/?key=$k   (started $(Get-Date -Format 'yyyy-MM-dd HH:mm'))" | Set-Content $link
                    break
                }
            }
        }
    }
    Start-Sleep 30
}
