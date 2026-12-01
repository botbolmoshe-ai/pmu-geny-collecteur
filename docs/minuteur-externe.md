# Minuteur externe du workflow « 01 — PMU Production »

Le déclencheur `schedule` de GitHub saute parfois des ticks. Un service gratuit
appelle donc GitHub toutes les 5 minutes pour lancer le contrôle léger. Le cron
GitHub reste en place comme doublon de secours.

## Comportement

- Appel : `workflow_dispatch` avec `mode=auto`, `secours=true`, `minuteur_externe=true`.
- Avec `secours=true`, le workflow passe par le contrôle léger (job `controle-echeances`),
  exactement comme un tick planifié : le cycle complet ne démarre que si une
  obligation est due.
- `minuteur_externe=true` n'est attesté « automatique » (recette) que si l'appel est fait
  avec le jeton du propriétaire du dépôt (voir `source_cycle`, `retrospective_production.py`).

## Mise en place

1. GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens**.
   - Repository access : uniquement `botbolmoshe-ai/pmu-geny-collecteur`.
   - Permission : **Actions : Read and write** (rien d'autre).
   - Choisir une expiration et noter la date de renouvellement.
2. Créer une tâche sur le service de minuteur (ex. cron-job.org) :
   - URL : `https://api.github.com/repos/botbolmoshe-ai/pmu-geny-collecteur/actions/workflows/pmu-v16.yml/dispatches`
   - Méthode : `POST`, fréquence : toutes les 5 minutes.
   - En-têtes :
     - `Authorization: Bearer <JETON>`
     - `Accept: application/vnd.github+json`
     - `X-GitHub-Api-Version: 2022-11-28`
     - `Content-Type: application/json`
   - Corps : `{"ref":"main","inputs":{"mode":"auto","secours":"true","minuteur_externe":"true"}}`
   - Succès attendu : réponse HTTP `204`.
3. Activer l'alerte d'échec du service (e-mail) et vérifier le premier run dans l'onglet Actions.

## Surveillance

- Un tick manquant se voit dans l'historique du service externe.
- Renouveler le jeton avant son expiration.
