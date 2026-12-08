# Supprime la tache planifiee du suivi fictif (le journal et le rapport sont conserves).
Unregister-ScheduledTask -TaskName "copybot-suivi-fictif" -Confirm:$false
Write-Output "Tache 'copybot-suivi-fictif' supprimee. Le journal reste dans data\forward."
