# Chaîne de production et apprentissage ML

Le workflow existant `.github/workflows/pmu-v16.yml` reste le seul orchestrateur
global. Les collecteurs d'historiques gardent leur groupe de concurrence commun
`pmu-donnees-production` pour sérialiser les écritures sur `pmu-data`.

## Ordre du cycle automatique

1. Restaurer `pmu-data` et réparer uniquement les ferrures reconnues comme erronées.
2. Traiter J : partants PMU, contexte, TOP3 direct/cotes et capture/inférence ML.
   La décision est limitée à J, 07 h–21 h Paris, strictement avant départ.
   L'historique Geny enrichit les données ; son absence ne bloque pas le chemin PMU.
3. Récupérer les arrivées manquantes de J-1, sans prévision rétrospective.
4. Préparer J+1 ; les historiques du lendemain sont prioritaires pendant la nuit.
5. Appeler **une fois** `pmu_geny.cycle_ml`, après les trois cycles.
6. Contrôler la qualité, archiver les diagnostics, persister `pmu-data`, puis
   synchroniser le registre avec le moteur Sheets existant.

La collecte d'historiques reste indépendante et respecte refus, délais et reprise.
Les expériences ML n'ajoutent aucun appel à PMU ou Geny.

## Capture et prédiction

`ml_v19.pmu_rows()` est l'extracteur partagé : identité exacte, historique relié,
forme PMU, âge, sexe, gains et ferrure, plus contexte sourcé disponible.
Les cotes, résultats et rapports sont exclus des variables du modèle.

Une capture existante n'est jamais réécrite ou enrichie après coup. Le défaut de
nom écrasé par le code de ferrure « PP » est corrigé pour les nouvelles captures.
La prédiction courante filtre les NP et refuse un statut NP inconnu ; ses versions
précédentes sont archivées. Le schéma `pmu-podium-v34` documente les nouveaux critères. Le schéma v33 reste
lisible pour un modèle historique déjà en service.

## Déclenchement quotidien

Le cycle ML est autorisé après 20 h Europe/Paris, sans fenêtre de quinze minutes.
`ml/cycle.json` conserve le jour et l'empreinte des captures/arrivées. Un cycle déjà
traité avec les mêmes données ne relance pas l'apprentissage. Des données nouvelles
autorisent une nouvelle tentative ; une interruption technique reste reprenable.
Le statut réel est écrit dans `ml/entrainement.json`, même sous les seuils.

```sh
python -m pmu_geny.cycle_ml --cache cache_pmu
```

Le mode manuel `entrainer_ml` du workflow force seulement la planification :
**les seuils et les contrôles de validation restent appliqués**.

## Validation et promotion

L'apprentissage utilise des captures antérieures au départ et des arrivées déjà
observées après le départ. Les historiques Geny enrichissent la ligne du partant
si la fiche est sourcée, reliée par identité, collectée avant le relevé et si
les performances datent d'un jour antérieur à la course. Les performances
historiques ne créent pas de nouvelles lignes supervisées.

La validation chronologique choisit entre régression logistique et gradient
boosting. Elle rapporte l'effet du retrait de chaque critère sur la validation.
Le jour test reste exclu du modèle candidat, et chaque étiquette d'apprentissage
doit être observée avant la première capture de la période qui l'évalue.
Les captures anciennes contribuent avec leurs seuls champs repris par le schéma
courant. Les seuils comptent les captures du schéma courant, appariées à une
arrivée PMU sourcée. La complétude exige, pour chaque ligne, forme PMU, distance,
discipline, âge, sexe et gains. La couverture de la ferrure, de l'historique
comparable, du driver et de l'entraîneur est publiée séparément. Les deux
derniers critères utilisent les identités explicites du PMU. Leur taux de
podium est lissé à partir des captures qualifiantes des 90 derniers jours,
dans la même discipline, avec au moins cinq participations sur deux courses.
Seules les arrivées déjà observées à l'instant du relevé entrent dans ce taux.

| Niveau | Courses qualifiantes | Observations qualifiantes | Courses prospectives | Complétude |
| --- | ---: | ---: | ---: | ---: |
| Préproduction | 150 | 1 500 | 30 | 80 % |
| Production validée | 300 | 3 000 | 100 | 90 % |

Les seuils sont configurables avec les variables GitHub Actions
`ML_PREPRODUCTION_*` et `ML_PRODUCTION_*` et les suffixes `COURSES`,
`OBSERVATIONS`, `PROSPECTIVES` et `COMPLETUDE`. Pour la complétude, utiliser
une valeur décimale entre 0 et 1. Une cohorte conserve ses seuils de lancement.

Après les seuils d'apprentissage de préproduction, le modèle candidat est
figé et évalué en parallèle du modèle en service. Chaque paire utilise le même
relevé PMU que le TOP3 direct. Elle compte une fois par course, après confirmation
de la publication du TOP3 direct avant départ puis vérification du podium définitif PMU.
Le contrôle de promotion a lieu sur la première cohorte atteignant l'effectif
prospectif fixé. Il exige une borne basse strictement positive pour l'intervalle
bootstrap apparié à 95 %, exprimé en chevaux retrouvés par course. Un rejet
laisse le modèle en service et le TOP3 direct disponibles. Le candidat n'est
pas réentraîné entre son évaluation et sa promotion. La décision exige également
le feu vert de recette structurelle #127, versionné dans
`pilotage/autorisation-promotion-ml.json`. Une version promue est comparée au
précédent modèle validé, si disponible, au fil de cohortes prospectives disjointes.
Une borne haute de l'intervalle apparié strictement négative entraîne le retour à
l'artefact précédent, avec décision persistée avant bascule.

Le cycle inscrit les effectifs, couvertures et résultats sous
`ml/maturite.json`. Une décision favorable ajoute `ml/preuve_promotion.json`
avec les empreintes de la version et les preuves appariées. Les indicateurs
sont relus dans « Data Quality & KPI » après synchronisation et visibles dans
la section « Maturité ML » du registre actuel de Streamlit. Les scores restent
non calibrés. Certaines arrivées historiques ne possèdent pas la preuve de
finalité exigée pour l'évaluation prospective actuelle.

Le [bilan du 29 novembre](docs/audit-industrialisation-ml-2026-11-29.md)
documente la couverture, les prévisions attestées et le rejeu comparé
CatBoost/LightGBM/Direct–ML.

## Analyse des écarts au podium

Après l’arrivée officielle, le diagnostic rapproche chaque sélection hors
podium et chaque cheval du podium manqué de la version publiée H-2 ou H-3.
Le diagnostic reprend le rang, l’écart de score avec le troisième du modèle,
les indicateurs Direct ou les entrées ML effectivement archivées et, lorsque
le même relevé PMU le documente, le rang ou l’incident de course. Les entrées
ML sont des observations, sans attribution du poids appris.

Dans « Résultats & Analyse » et Streamlit, la paire du bilan reste prioritaire.
Les rapprochements antérieurs peuvent être relus si les empreintes des prévisions
correspondent. Le diagnostic utilise exclusivement les fichiers existants.

Le Direct rejoue deux variantes sur les entrées figées. La première reprend
l’essai de forme au même mode de départ. La seconde teste un seul échange entre
le troisième et le quatrième si leur écart est au plus de 0,15 point,
si chacun dispose d’au moins trois sorties Geny exploitables et si le quatrième
a au moins trois sorties à distance proche avec une proportion supérieure d’au
moins 15 points à celle du troisième. Le résultat est exprimé en chevaux
retrouvés par rapport au Direct publié. Les seuils de cette seconde variante
sont exploratoires et demandent un contrôle prospectif sur des courses
ultérieures, appariées avec le Direct par course et par jalon, avant décision.
Les incidents de la course ne participent à aucun rejeu.

## Interactions métier face aux cotes

Le rejeu en lecture seule ci-dessous réserve les courses attelées de Vincennes
à partir du 4 décembre. Il ajuste une logistique sur les courses antérieures
dont l'arrivée était déjà publiée au premier relevé de test. Chaque marché
comparé doit couvrir les mêmes partants au même horodatage de capture.
Les cotes restent un comparateur externe. Le rapport donne les effectifs,
la couverture, les podiums retrouvés et les écarts appariés par course.

```sh
python -m pmu_geny.experience_interactions_ml --cache reference_pmu \
  --arrete 2026-12-08T17:20:00+00:00 --debut-test 2026-12-04
```

Le parcours repose sur les sorties Geny comparables par hippodrome, piste et
distance. La forme de l'écurie utilise les arrivées attelées lues au cours des
30 jours précédents pour le même entraîneur, avec au moins cinq partants sur
deux courses. Le risque de faute rapporte les disqualifications documentées à
l'activité récente. Le rang des gains dans le lot figé décrit l'engagement
relatif. Les situations objectif du jour et transition sont codées séparément
uniquement si une déclaration préalable les attribue à l'entraîneur ou au
driver. Une rentrée, une mention éditoriale seule ou une contradiction ne
renseigne aucun indicateur d'intention du modèle.

## Expérience sans promotion

Dans le workflow, choisir `experience_ml` et renseigner `ml_validation` et `ml_test`
au format AAAA-MM-JJ. Le résultat est persisté sous
`ml/experiences/manuel-<run_id>/`, avec modèle expérimental, rapport, scores et
empreintes SHA-256. Cette action ne modifie pas `ml/modele.joblib`.

En local :

```sh
python -m pip install -r requirements-ml.txt
python -m pmu_geny.experience_ml --cache reference_pmu \
  --sortie resultats/experience --validation 2026-11-14 --test 2026-11-15
```

Les dates ci-dessus rejouent une expérience historique. Réutiliser cette journée
pour régler les paramètres empêcherait d'en faire un nouveau test indépendant.

## Entretien et contrôles

- Les versions ML sont centralisées dans `requirements-ml.txt`, partagé par CI et production.
- La CI couvre `pmu_geny/**`, `tests/**`, `scripts/**`, les dépendances et workflows.
  La liste manuelle de fichiers qui risquait d'oublier les nouveaux modules est retirée.
- Le second appel de prédiction ML dépendant de Geny et le triple déclenchement
  potentiel de l'entraînement dans `auto_v18` sont retirés.
- Les anciennes captures, données, modèles expérimentaux et branches de travail
  non fusionnées ne sont pas supprimés par cette intégration.

```sh
python -m compileall -q pmu_geny scripts tests
python -m unittest discover -s tests -p 'test_*.py' -q
```

## Profil des partants

Le TOP3 direct évalue les deux fonctions de `pmu_geny/profils_partants.py` sur
les historiques Geny reliés au partant, sourcés et capturés avant la décision.
La version `trot-attele-v3` exige un partant confirmé par le PMU. Elle mesure
la fiabilité sur les dix sorties attelées les plus récentes de l'année, ou
toutes si le cheval en a entre six et neuf. Chaque résultat de cette fenêtre
doit permettre de distinguer une disqualification. Les absences, abandons
et résultats ambigus suivent les codes de la source, sans assimiler un
abandon à une disqualification. Les gains de carrière sont ceux du relevé
PMU pré-départ, exprimés en euros.

- **Crack confirmé** en violet/or. Au moins 250 000 € de gains en carrière et
  au plus 20 % de disqualifications sur la fenêtre de fiabilité. Sur 365 jours,
  deux podiums en Groupe I ou II dont une victoire, avec au moins un de ces
  podiums dans les 120 derniers jours.
- **Haut potentiel** en bleu/turquoise. De 2 à 5 ans, six sorties documentées
  dans l'année dont les trois plus récentes sur 120 jours. Parmi ces trois,
  au moins deux podiums dont une victoire et un podium à ±250 m de la
  distance cible. La moyenne des trois dernières doit dépasser celle des
  trois précédentes d'au moins un point sur cinq (barème de forme du direct).
  Au plus 10 % de disqualifications sur la fenêtre de fiabilité et au moins
  deux sorties en Groupe I, II ou III sur 365 jours, espacées de 30 jours ou
  plus, dont une dans les 120 derniers jours.

Le fichier de prévision conserve deux états indépendants, `est_crack` et
`est_haut_potentiel`. `true` indique que la règle est satisfaite, `false` que
les preuves sont suffisantes et les critères non atteints, et `null` que la
règle est non évaluable. Les états accompagnent les indices, l'identité et
la source Geny lorsqu'elles sont disponibles, la couverture, la version des
règles et les dates de relevé et de calcul.

Dans les deux colonnes existantes du registre, « Profil du cheval » contient
les deux libellés en cas de cumul et « Profil · Indices » contient leurs preuves
ou les motifs d'indisponibilité. Le violet/or est prioritaire pour le nom et
la cellule de profil en cas de cumul. Streamlit utilise la même palette et
affiche les deux badges dans la fiche du cheval. Le filtre « Haut potentiel »
inclut les profils cumulés.

À score direct identique, le départage historique s'applique dans l'ordre
Crack confirmé, Haut potentiel puis numéro du partant. L'expérience ML évalue
chaque signal et leur combinaison sur des captures chronologiques disjointes.
Le comparateur Direct rejoue ce départage sur les versions publiées avant
départ et relues dans Sheets, avec arrivées admissibles. Les captures ML
enregistrent ces états pour la recherche. Les signaux absents ou non
évaluables restent manquants. La commande de rejeu et les effectifs sont
documentés dans [l'audit du ticket 98](docs/audit-ticket-98.md).

## Validation indépendante du trot attelé

Le workflow « Validation ML trot attelé » s'exécute le mardi à 6 h 23,
heure de Paris, et à la demande. Il lit `pmu-data` et garde ses modèles
et son état dans l'artefact Actions `validation-ml-attele`. Le premier
modèle logistique est figé. Les nouveaux labels admissibles alimentent un
candidat distinct dès qu'une place est disponible. Un candidat reste
figé jusqu'à 100 comparaisons appariées. Chaque nouvel entraînement exige
un changement d'empreinte du corpus. Les modèles et publications de la
chaîne PMU suivent toujours leurs procédures existantes.

Le fichier `bilan.json` compare le Direct, la référence et le candidat sur
des captures horodatées postérieures au figement de chaque modèle, avec les
mêmes partants au même relevé et un podium PMU définitif. Les résultats
de Vincennes figurent dans le bilan. Les sélections ML sont calculées
après course à partir de ces captures et ne constituent pas une
publication pré-départ. Les anciennes archives avec podium définitif
peuvent servir à l'entraînement. Les comparaisons exigent aussi les statuts
finaux des partants. La promotion relève du processus de production.

La dernière exécution réussie fournit l'état à reprendre. En cas d'artefact
expiré ou introuvable, l'exécution signale l'échec de restauration pour
éviter de recommencer silencieusement une cohorte.
