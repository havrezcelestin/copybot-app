# Suivi quotidien avec de l'argent FICTIF (aucun ordre reel, aucune cle).
# 1. telecharge les nouvelles bougies journalieres de Binance (API publique, gratuite)
# 2. rejoue la strategie figee et inscrit les nouveaux jours au journal
# 3. met a jour l'app telephone sur GitHub Pages (si publier_app.ps1 a ete configure)
# Les jours ou le PC etait eteint sont rattrapes automatiquement.
# Journal d'execution : data\forward\taches.log (UTF-8).
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$exe = Join-Path $root ".venv\Scripts\copybot.exe"
$logDir = Join-Path $root "data\forward"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "taches.log"
$utf8 = New-Object System.Text.UTF8Encoding($false)
function Write-Log([string]$text) { [System.IO.File]::AppendAllText($log, $text + "`r`n", $utf8) }
$env:PYTHONIOENCODING = "utf-8"
Set-Location $root
Write-Log "==== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===="
# cmd.exe ecrit la sortie telle quelle (UTF-8) dans le journal.
cmd /c "`"$exe`" data fetch --exchange binance --symbols BTC/USDT,ETH/USDT,SOL/USDT --timeframes 1d,1h >> `"$log`" 2>&1"
$fetch = $LASTEXITCODE
cmd /c "`"$exe`" paper update >> `"$log`" 2>&1"
$update = $LASTEXITCODE
$publish = 0
if ($update -eq 0) {
    $script = Join-Path $PSScriptRoot "publier_app.ps1"
    cmd /c "powershell -NoProfile -ExecutionPolicy Bypass -File `"$script`" >> `"$log`" 2>&1"
    $publish = $LASTEXITCODE
}
Write-Log "fetch=$fetch update=$update publish=$publish"
if ($fetch -ne 0 -or $update -ne 0 -or $publish -ne 0) { exit 1 }
exit 0
