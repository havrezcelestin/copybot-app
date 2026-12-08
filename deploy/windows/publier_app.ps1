# Publie l'app telephone (argent FICTIF) sur GitHub Pages.
# Premiere fois (une seule) :
#   .\deploy\windows\publier_app.ps1 -Repo https://github.com/TON-PSEUDO/copybot-app.git
#   -> clone le depot dans data\app-pages ; Windows demande de se connecter a GitHub (fenetre du navigateur).
# Ensuite, sans argument (la tache quotidienne le fait toute seule) :
#   .\deploy\windows\publier_app.ps1
# Ce qui est publie : l'interface (app\) et status.json. Aucune cle, aucun mot de passe, aucune donnee perso.
param([string]$Repo = "")
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$exe = Join-Path $root ".venv\Scripts\copybot.exe"
$pages = Join-Path $root "data\app-pages"
$env:PYTHONIOENCODING = "utf-8"

if ($Repo -ne "") {
    if ($Repo -notmatch '^https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+\.git$') {
        Write-Output "Adresse refusee : il faut la forme https://github.com/PSEUDO/DEPOT.git"
        exit 1
    }
    if (Test-Path (Join-Path $pages ".git")) {
        Write-Output "Deja configure dans $pages (rien n'est ecrase)."
    } else {
        git clone $Repo $pages
        if ($LASTEXITCODE -ne 0) { Write-Output "Clonage impossible : le depot existe-t-il ?"; exit 1 }
        git -C $pages symbolic-ref HEAD refs/heads/main  # GitHub Pages publie la branche main
    }
}
if (-not (Test-Path (Join-Path $pages ".git"))) {
    Write-Output "Publication non configuree (lancer une fois avec -Repo). Rien n'est publie."
    exit 0
}
if (Test-Path (Join-Path $pages ".github\workflows\suivi.yml")) {
    Write-Output "La publication est faite par le cloud GitHub (deploy\cloud). Rien n'est publie depuis ce PC."
    exit 0
}
& $exe paper export --out $pages
if ($LASTEXITCODE -ne 0) { Write-Output "Export refuse : rien n'est publie."; exit 1 }
Set-Location $pages
git config user.name "copybot"
git config user.email "copybot@localhost"
New-Item -ItemType File -Force ".nojekyll" | Out-Null
git add -A
git diff --cached --quiet
if ($LASTEXITCODE -eq 0) { Write-Output "Rien de nouveau a publier."; exit 0 }
git commit -q -m "Suivi fictif du $(Get-Date -Format 'yyyy-MM-dd')"
git push -q origin HEAD
if ($LASTEXITCODE -ne 0) { Write-Output "Envoi vers GitHub impossible (connexion ?)."; exit 1 }
Write-Output "App publiee."
exit 0
