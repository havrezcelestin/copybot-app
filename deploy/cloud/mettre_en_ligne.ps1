# Met le suivi FICTIF dans le cloud de GitHub (plus besoin du PC). Aucun ordre reel, aucune cle.
# Utilise le depot de l'app deja configure par deploy\windows\publier_app.ps1 (data\app-pages).
#   1. code       -> branche " moteur " (a relancer apres chaque modification du code)
#   2. journaux   -> branche " etat "   (une seule fois ; ensuite c'est le cloud qui les tient)
#   3. travail quotidien -> .github/workflows/suivi.yml sur la branche " main "
# Le depot est PUBLIC : le code et les journaux fictifs deviennent visibles (aucun secret dedans).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$pages = Join-Path $root "data\app-pages"
if (-not (Test-Path (Join-Path $pages ".git"))) {
    Write-Output "Depot de l'app non configure (deploy\windows\publier_app.ps1 -Repo ...). Rien n'est fait."
    exit 1
}
$remote = (git -C $pages remote get-url origin).Trim()
if ($remote -notmatch '^https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+\.git$') {
    Write-Output "Adresse du depot inattendue : $remote"
    exit 1
}

# 1. Code : la branche moteur suit la branche master de ce projet (ajouts seulement)
git -C $root push -q $remote "refs/heads/master:refs/heads/moteur"
if ($LASTEXITCODE -ne 0) { Write-Output "Envoi du code impossible."; exit 1 }
Write-Output "Code envoye (branche moteur)."

# 2. Journaux : une seule fois. Si la branche etat existe deja, le cloud est le seul a l'ecrire.
git ls-remote --exit-code --heads $remote etat | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Output "Branche etat deja en ligne : les journaux du cloud ne sont jamais remplaces."
} else {
    $tmp = Join-Path $env:TEMP ("copybot-etat-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force (Join-Path $tmp "forward\challenger") | Out-Null
    $src = Join-Path $root "data\forward"
    foreach ($f in @("suivi.json", "journal.jsonl", "rapport.md", "challenger\challenger.json", "challenger\journal.jsonl")) {
        $p = Join-Path $src $f
        if (Test-Path $p) { Copy-Item $p (Join-Path $tmp "forward\$f") }
    }
    Set-Content -Path (Join-Path $tmp "README.md") -Encoding utf8 -Value "Journaux du suivi FICTIF (argent fictif, aucun ordre reel). Ecrits uniquement par le travail quotidien GitHub Actions."
    git -C $tmp init -q -b etat
    git -C $tmp config user.name "copybot"
    git -C $tmp config user.email "copybot@localhost"
    git -C $tmp add -A
    git -C $tmp commit -q -m "Etat initial du suivi fictif"
    git -C $tmp push -q $remote "etat:refs/heads/etat"
    if ($LASTEXITCODE -ne 0) { Write-Output "Envoi des journaux impossible."; exit 1 }
    Remove-Item -Recurse -Force $tmp
    Write-Output "Journaux envoyes (branche etat)."
}

# 3. Travail quotidien sur main (en gardant l'app deja publiee)
git -C $pages pull -q --ff-only origin main
$wf = Join-Path $pages ".github\workflows"
New-Item -ItemType Directory -Force $wf | Out-Null
Copy-Item (Join-Path $PSScriptRoot "suivi.yml") (Join-Path $wf "suivi.yml") -Force
git -C $pages config user.name "copybot"
git -C $pages config user.email "copybot@localhost"
git -C $pages add -A
git -C $pages diff --cached --quiet
if ($LASTEXITCODE -ne 0) {
    git -C $pages commit -q -m "Suivi fictif quotidien dans le cloud (GitHub Actions)"
    git -C $pages push -q origin HEAD:main
    if ($LASTEXITCODE -ne 0) { Write-Output "Envoi du travail quotidien impossible."; exit 1 }
    Write-Output "Travail quotidien en ligne : un premier essai demarre maintenant (onglet Actions)."
} else {
    Write-Output "Travail quotidien deja a jour."
}
exit 0
