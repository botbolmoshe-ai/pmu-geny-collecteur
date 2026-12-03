# PMU · Bilan métier du 3 décembre 2026

Checkpoint `pmu-data` [37356edc](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/tree/37356edc5826259797bcc4bccf875a394f8a036e), arrêté à 11 h 56 UTC. Périmètre des tickets [#112](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/issues/112), [#180](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/issues/180) et [#130](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/issues/130).

## Provenance et qualité

- 336 captures archivées, 324 admises par le cycle courant pour 4 289 observations. Les deux anciens schémas représentent les 99 courses admissibles écartées du compteur qualifiant. Sur 225 courses qualifiantes, 2 794 des 2 967 observations couvrent les six champs obligatoires (94,17 %).
- Dans ces 2 967 observations, historique comparable 597 (20,1 %), driver 866 (29,2 %), entraîneur 584 (19,7 %), tandem 16 (0,54 %), comparaison ferrures 626 (21,1 %), avis PMU structuré 0. Le dernier ajustement actif compte 181 chronos comparables. Sur les lignes qualifiantes, 2 088 n’ont aucune association à un historique. L’aptitude historique dans le schéma actif, l’avis expert et l’information écurie sont à zéro lors du dernier ajustement.
- Sur 880 rapprochements d’archives Geny relues à capture identique, la nouvelle aptitude normalisée renseigne 586 observations et l’ancienne zéro. L’audit distingue 794 observations de disqualification documentées des 880 valeurs historiques produites par le calcul ancien. Le rejeu par journées manque encore de données datées présentes à la fois en entraînement et en test pour isoler l’effet de ces critères.
- Le cache contient 2 221 carrières horodatées et 66 690 lignes (66 686 signatures distinctes cheval/date/hippodrome/discipline/distance/rang/chrono). 36 141 lignes ont un driver Geny, aucune n’a de champ entraîneur Geny renseigné. 46 697 contiennent un chrono, 55 825 une ferrure datée. Les libellés historiques de driver peuvent être abrégés. L’heure de capture de carrière et les partants isolés ne fournissent pas, à eux seuls, les listes complètes et les preuves pré-départ nécessaires pour créer de nouvelles courses d’apprentissage. Les captures déjà figées restent la référence.
- W03 comptabilise 409 cibles ferrures, 401 carrières distinctes et 10 865 lignes manquantes. 10 736 lignes relèvent d’une carrière sans archive diagnostique dans le corpus et 129 d’une ligne non rapprochée dans les archives présentes. La réparation locale a lu 53 archives, ajouté zéro ferrure et zéro départ. Deux passages donnent les mêmes effectifs. Les 443 carrières distinctes restantes et les 1 976/2 584 cibles complétées sont des compteurs W03 séparés. Le compteur de 428 du ticket #180 correspond à un checkpoint antérieur.
- Le pilote [Geny/ZEturf](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/40dc2bae320b9ff8d27eed1942c4556e620ce017/experiments/avis_multisources/bilan-vincennes-2026-12-03.md) couvre huit courses de Vincennes. L’union PMU/ZEturf passe de 63 à 72 partants renseignés sur 110 (+8,2 points). Le contenu éditorial Geny reste à mesurer. Les commentaires et les relevés 24H au Trot restent en observation.

## Prédiction et calibration

Le comparatif historique couvre 241 courses et donne 1,066 Direct / 1,046 ML. Le comparatif strict exige un relevé commun, les mêmes identités, une preuve Sheets et un podium PMU définitif. Les lignes ci-dessous recouvrent des populations différentes selon la phase.

| Phase | Courses | Direct sur 3 | ML sur 3 | Écart ML − Direct et IC 95 % |
|---|---:|---:|---:|---|
| Courant | 133 | 1,083 | 1,053 | −0,030 [−0,165 ; +0,098] |
| H−3 | 55 | 1,091 | 0,964 | −0,127 [−0,327 ; +0,073] |
| H−2 | 88 | 1,091 | 0,977 | −0,114 [−0,273 ; +0,045] |

Parmi les 119 publications courantes non retenues, 31 n’avaient pas de preuve de podium définitif, 38 de preuve de relecture Sheets et 50 avaient des listes classées différentes. Sur les 97 courses courantes disposant aussi de cotes au même relevé, les favoris PMU trouvent 1,495 cheval sur 3 et le Direct 1,082. Les cotes servent uniquement à ce comparatif. Le rapport JSON détaille les chevaux manqués et les sélections hors podium par course. Les archives ne permettent pas d’attribuer causalement une erreur à une variable.

Le rejeu expérimental retient 219 courses avec labels attestés et évalue 143 courses dans 10 blocs. La réserve des 1er et 2 décembre laisse 16 courses et 220 partants derrière une seule coupure d’entraînement et de calibration. Les 105 exclusions supplémentaires pour podium définitif non prouvé s’ajoutent aux 12 captures non admissibles. Les fenêtres sont en heure de Paris, avec contrôle d’antériorité des labels sur le relevé suivant.

| Variante | Sur 143 courses | Réserve, sur 16 | Brier sur la réserve |
|---|---:|---:|---:|
| Logistique | 1,042 | 1,000 | 0,1655 |
| Gradient Boosting réentraîné | 0,916 | 0,875 | 0,1689 |
| LightGBM par course | 0,958 | 0,938 | 0,1682 |
| Logistique enrichie Geny | 1,007 | 0,875 | — |

- Sur 62 courses au relevé exactement commun avec le Direct publié, l’hybride à rangs équipondérés gagne +0,129 [−0,032 ; +0,306]. Sur les neuf courses communes de la réserve, il gagne +0,444 [0 ; +0,889]. La faible taille de la réserve justifie une série prospective avant décision.
- La correction ferrure a été testée sur 45 courses où l’historique comparable était suffisant. Écart −0,022 [−0,067 ; 0]. Le tandem seul n’a aucune course exploitable avec au moins trois courses communes, un taux lissé et une référence driver. Le risque DAI reste en qualification faute de preuve suffisante pour isoler une correction de la pénalité déjà portée par la forme.
- IPR v1 perd 0,387 face au Direct sur 31 courses H−3 et 0,304 sur 46 courses H−2 appariées. Poursuivre la qualification du signal par discipline avec le registre existant. Les résultats présents ne justifient aucune promotion, y compris pour l’hybride. Le modèle en service peut être le candidat actif de repli, distinct des candidats de ce rejeu.

## Publication et reprise

Le nouveau tableau partage cinq axes et les mêmes mesures dans Sheets et Streamlit. Le premier passage du moteur avec l’en-tête existant sauvegarde l’onglet entier dans une copie masquée et remplace les anciennes valeurs dans la même opération Sheets. Le `sheetId` du tableau reste celui du registre. Les publications suivantes réécrivent une grille complète lorsqu’elle a changé et en vérifient la relecture. Le passage quotidien existant conserve les relevés dans « Historique qualité ». Les variations n’utilisent que les relevés de même indicateur, même définition et jour exact.

Pour reproduire le rejeu, extraire le checkpoint en dehors de la copie de travail, installer les dépendances ML et LightGBM pour tester le ranker, puis lancer depuis la racine du dépôt.

```bash
PYTHONPATH=. python scripts/audit_industrialisation_ml.py \
  --cache /chemin/cache --revision 37356edc5826259797bcc4bccf875a394f8a036e \
  --arrete 2026-12-03T11:56:00+00:00 --debut-test-final 2026-12-01 \
  --diagnostiquer-archives --ranker lightgbm --sortie /chemin/rapport.json
```

Priorités de la prochaine mesure. Identifier les dossiers ferrures éligibles à une collecte ciblée dans les plages W03 existantes. Qualifier les identités driver Geny sur les archives et les relier aux captures disponibles à leur date. Accumuler en parallèle des observations H−3/H−2 pour l’hybride et l’aptitude normalisée. L’activation de la nouvelle grille dépend de la fusion de cette PR et du prochain passage du moteur existant.
