# Recette hors production des sorties PMU à Vincennes

Rejeu de la R1 du jeudi 3 décembre 2026 sur une copie de [pmu-data à 90f90193](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/tree/90f90193537967e1435642f263fe5e2316e1d5b9). Le script applique le plan d’écriture et les contrôles du registre à des lignes en mémoire. Les sources ont été relues le 4 décembre 2026 entre 08 h 32 et 08 h 35 UTC.

| Course | Discipline | Partants effectifs vérifiés | Sorties classées |
|---|---|---:|---:|
| R1C1 | Attelé | 16 | 12 |
| R1C2 | Attelé | 10 | 7 |
| R1C3 | Monté | 10 | 7 |
| R1C4 | Attelé | 12 | 6 |
| R1C5 | Attelé | 13 | 11 |
| R1C6 | Attelé | 16 | 12 |
| R1C7 | Attelé | 18 | 18 |
| R1C8 | Monté | 11 | 10 |
| **Total** | | **106** | **83** |

- W01 a ajouté 104 lignes, dont 83 rangs et 21 disqualifications attestées. Deux autres partants disqualifiés n’avaient pas de carrière Geny complète associée dans ce checkpoint. Les cinq non-partants sont absents des sorties.
- Le deuxième passage W01 a ajouté zéro ligne, modifié zéro cellule et relevé zéro doublon.
- W02 a rejoué la ligne publique Geny d’**Istoric Mauzun** (ID Geny 2676524, n° 4), premier du Prix du Sap, à l’attelé sur 2 100 m. La même ligne est passée de « PMU confirmé · En attente de Geny » à « Confirmé par Geny », avec zéro ajout. Le rejeu partiel repose sur la performance visible de la fiche publique. [Participants PMU](https://online.turfinfo.api.pmu.fr/rest/client/1/programme/03122026/R1/C1/participants) · [Fiche Geny](https://www.geny.com/cheval/2676524-istoric-mauzun) · [Arrivée Geny](https://www.geny.com/course/1702104-2026-12-03-vincennes-prix-du-sap/arrivee-rapports)
- Les empreintes SHA-256 des 11 968 fichiers de carrières validées, versions, pronostics, jalons, publications et arrivées archivées sont identiques après la recette.

W01 sauvegarde les sorties sous `sorties_pmu/` après contrôle de l’arrivée définitive. W02 conserve chaque observation distincte sous `sorties_pmu_geny/` et publie le dernier rapprochement attesté. En cas d’écart, la ligne indique « À vérifier » et les observations successives restent consultables. Lorsqu’une ancienne ligne Geny correspond à la même sortie, le moteur conserve sa clé Sheets et y ajoute la clé stable PMU. Les états des carrières Geny continuent à reposer sur les performances Geny.

## Rejouer

Depuis la racine du dépôt, avec les dépendances Python et une copie du checkpoint. La dernière commande de recette utilise les fichiers téléchargés et le cache temporaire.

```bash
revision=90f90193537967e1435642f263fe5e2316e1d5b9
git fetch origin "$revision"
cache_recette=$(mktemp -d)
sources_recette=$(mktemp -d)
git archive "$revision" | tar -x -C "$cache_recette"
base_pmu=https://online.turfinfo.api.pmu.fr/rest/client/1/programme/03122026
curl -fsS "$base_pmu" -o "$sources_recette/programme.json"
for n in 1 2 3 4 5 6 7 8; do
  curl -fsS "$base_pmu/R1/C$n/participants" -o "$sources_recette/C$n.json"
done
curl -fsSL https://www.geny.com/cheval/2676524-istoric-mauzun -o "$sources_recette/istoric.html"
PMU_SHEETS_CONTROLES="$cache_recette/controles.jsonl" PYTHONPATH=. \
  python scripts/recette_sorties_pmu.py "$cache_recette" "$sources_recette"
python -m unittest discover -s tests -q
```
