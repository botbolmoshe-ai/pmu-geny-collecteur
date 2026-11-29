# Production PMU du 29 novembre 2026

## Constat vérifié

Le programme PMU sauvegardé contient 68 courses découvertes, dont 29 sélectionnées en P1/P2. Les règles étendent les jalons aux courses de trot de chacune des quatre réunions suivies. Les cinq courses ajoutées sont R5C1, R8C7, R8C9, R16C6 et R16C8. Chacune porte le motif `ALLOCATION_INFERIEURE_SEUIL_P2`. Les 34 courses attendues ont des partants préparés, une paire publiée et une évaluation vérifiée. Il y a 26 évaluations H-2 et huit H-3. [Instantané des données](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/tree/a0472f0b85faffdbaa1139bd25db76ef0788a9be)

À Reims, le premier départ était à 13 h 30 Paris. Les huit paires H-3 ont été certifiées à 10 h 19 min 44 s. Le H-2 ouvrait à 10 h 35 pour une cible de 11 h 30. Le dernier passage du workflow 02 avant cette fenêtre a planifié à 10 h 30 min 13 s et n’a pas demandé de secours, le jalon n’étant pas encore ouvert. Le prochain cycle 01 a planifié à 13 h 52, après le premier départ. Le H-2 n’a donc jamais été certifié et le rapprochement a utilisé les H-3 existants. L’heure de début indiquée sur l’ancien agrégat incomplet provenait du plan d’un contrôle ultérieur, sans calcul H-2. [Publication H-3](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46246714639) · [Passage 02](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46247519764) · [Reprise 01](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46264476970)

| Réunion | Échéance H+30 Paris | Début Paris | Retard au début | Relecture Sheets Paris |
| --- | --- | --- | --- | --- |
| R5 | 15:22 | 16:28:26 | 1 h 06 min 26 s | 16:28:52 |
| R8 | 17:00 | 19:11:05 | 2 h 11 min 05 s | 19:11:27 |
| R16 | 17:30 | 19:11:04 | 1 h 41 min 04 s | 19:11:27 |
| R15 | 17:43 | 19:11:02 | 1 h 28 min 02 s | 19:11:27 |

Le workflow 02 a demandé le secours de 16 h 27 pour R5. Le cycle 01 suivant a démarré à 19 h 10 et a traité les trois autres réunions. Les rapprochements et la relecture ont abouti dans ces cycles, sans conflit pmu-data constaté dans leurs journaux. Les journaux ne donnent pas la raison pour laquelle GitHub n’a créé aucun autre run 01 programmé pendant ces intervalles. Le verrou de publication a, en revanche, fait attendre le job 02 du matin environ deux minutes avant son exécution. Un incident distinct de publication de huit carrières a été observé sur 02 à 14 h 26 et traité par la PR #159. [Secours de R5](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46278493622) · [Cycle des trois réunions](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46293664139) · [Incident carrières](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46267255280) · [PR #159](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/pull/159)

## Reproduction hors réseau

Les contrôles peuvent être relus avec le code courant sur la branche de données. Les deux instantanés sont `fbdadd5cfbdc2dd88fdf83e0ad310001d6da94d5` pour l’état relu à 10 h 30 et `a0472f0b85faffdbaa1139bd25db76ef0788a9be` après les rapprochements. Extraire les instantanés avec `git archive` dans deux répertoires temporaires distincts. Sur le premier, appeler `planifier` aux heures UTC 09:30:13, 09:35:00 et 12:30:00. R16 H-2 est respectivement à venir, dû et fermé. Sur le second, appeler `perimetre_du_jour` et `source_rows` à 19:00 UTC et comparer les clés `2026-11-29_RnCn`. Les deux projections donnent 34 évaluations dont huit H-3. Les dates et délais du tableau proviennent des quatre fichiers de `rapprochements/`.

## Reprises en production

- Les jalons relisent le périmètre après acquisition et ne demandent que les courses restant à attester. Une fois le premier départ passé, l’état enregistre le motif et l’heure du contrôle. L’heure d’un contrôle tardif ne sert plus d’heure de démarrage fictive.
- Les réunions observées restent dans la file H+30 jusqu’à la confirmation du périmètre et de Sheets, y compris après une interruption de plus de 36 h. Une relecture partiellement conforme certifie les réunions vérifiées et laisse les autres à reprendre.
- Les workflows Geny réévaluent les obligations PMU dans des jobs existants, sans ouvrir de nouveau cycle Geny à la fin du secours. Les crons, budgets et verrous Geny restent ceux de la PR #158. Le secours dépend de la disponibilité d’au moins un workflow éligible pendant la fenêtre. Passé le premier départ, seul le rapprochement reste récupérable.
- Le référentiel relie chaque course à la clé `date_RnCn`. Les deux onglets métier conservent pour chaque ligne la clé qu’ils ont déjà publiée. Les colonnes de supervision sont ajoutées sans modifier les historiques de chevaux. L’option `sans_relais_geny` permet une vérification du workflow 01 sans demander de collecte Geny.
