# Cree la tache planifiee Windows "copybot-suivi-fictif" : chaque jour a 03:00 (heure locale),
# apres la cloture journaliere de minuit UTC. Si le PC etait eteint, elle se lance au demarrage suivant.
# Elle tourne avec votre compte, seulement quand vous etes connecte : aucun mot de passe demande.
# Pour la supprimer : .\deploy\windows\desinstaller_tache.ps1
$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "suivi_quotidien.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At 3am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName "copybot-suivi-fictif" -Action $action -Trigger $trigger -Settings $settings `
    -Description "copybot : suivi quotidien avec de l'argent fictif (aucun ordre reel)" | Out-Null
Write-Output "Tache 'copybot-suivi-fictif' creee : chaque jour a 03:00, rattrapage au demarrage si le PC etait eteint."
