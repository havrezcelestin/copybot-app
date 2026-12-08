# Recopie sur ce PC les journaux tenus par le cloud (branche " etat "), pour " copybot paper status ",
# " copybot paper review " ou " copybot doctor ". Lecture seule cote GitHub : rien n'est envoye.
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$pages = Join-Path $root "data\app-pages"
if (-not (Test-Path (Join-Path $pages ".git"))) { Write-Output "Depot de l'app non configure."; exit 1 }
$remote = (git -C $pages remote get-url origin).Trim()
$copy = Join-Path $root "data\etat-cloud"
if (Test-Path (Join-Path $copy ".git")) {
    git -C $copy pull -q --ff-only origin etat
} else {
    git clone -q --branch etat --single-branch $remote $copy
}
if ($LASTEXITCODE -ne 0) { Write-Output "Lecture des journaux du cloud impossible."; exit 1 }
$dst = Join-Path $root "data\forward"
New-Item -ItemType Directory -Force (Join-Path $dst "challenger") | Out-Null
Copy-Item -Recurse -Force (Join-Path $copy "forward\*") $dst
Write-Output "Journaux du cloud recopies dans $dst."
exit 0
