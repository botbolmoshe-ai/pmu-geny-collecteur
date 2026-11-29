# Audit ML PMU du 29 novembre 2026

**Décision.** Maintenir le Direct en service. Le ML actif reste expérimental et le
candidat logistique déjà enregistré poursuit son observation. Le rejeu CatBoost,
LightGBM et hybride ne démontre pas de gain reproductible. Le ticket de recette
structurelle #127 reste ouvert au moment de l'audit, après l'intégration de #160.

## Périmètre et sources

- `main@10f658b` pour le code de départ et `pmu-data@adbd1d7` pour les observations au
  29 novembre à 19:46 UTC. La couverture de référence est recalculée sur le dernier
  checkpoint publié le 26 novembre, `pmu-data@82e2ac2`, arrêté à 16:57 UTC.
- #53 et #112 définissent la maturité, l'enrichissement et les audits temporels.
  #95 et #96 ont testé le départ et les chronos. #113 a porté le contrat actif à
  59 champs, dont les deux profils et leurs indicateurs de manque. #119 et #126 ont
  structuré les archives Geny et produit cinq signaux hors contrat actif.
  #101 documente Crack et Haut potentiel. #114 et #115–117 documentent l'IPR
  observé. #87 et #88 tracent la correction de l'identité ML. #130 couvre le
  Direct expérimental et #134/#138 la collecte et la réconciliation Geny.
- V20.1 fournit la doctrine de comparaison et la définition d'un outsider
  (rang de cote supérieur à trois au même relevé). Le nouvel audit applique cette
  définition aux seules cotes complètes, horodatées et communes au relevé. Aucune
  cote, aucun rang de marché et aucun rapport ne passent dans les matrices ML.

## Couverture et contribution des variables

Le cycle accepte 292 des 296 captures (3 842 lignes) contre 218/238 (2 876 lignes)
le 26 novembre. Le schéma de maturité retient 193 courses et 2 520 lignes, contre
119 et 1 554. Les six critères essentiels sont complets sur 2 382/2 520 (94,52 %)
contre 1 468/1 554 (94,47 %). Ces effectifs de maturité utilisent le contrat
historique du cycle. Le rejeu ci-dessous impose aussi la preuve du podium
définitif.

| Famille | Source → parsing et stockage pré-départ | Renseigné le 26 → le 29, sur les lignes qualifiantes | Utilisation et contribution mesurée |
| --- | --- | ---: | --- |
| Forme PMU / régularité / disqualification / repos | Musique du partant PMU → `_form_score`, `_musique_pmu`; sorties Geny → `features`, dates et discipline filtrées → `ml/instantanes` | Forme PMU complète 1 468 → 2 382; sorties 120 j 207 → 449; repos 199 → 435 | ML actif. Ablation de la famille forme/régularité/parcours, référence moins variante +0,126 [−0,018 ; +0,270]. Signal suggestif. |
| Chronos et contexte Geny | Archive de carrière sourcée → `structure_geny`, `chronos_comparables`; jour, discipline et comparabilité → capture | Chrono comparable 27 → 100; chrono sur parcours 0 → 51 | Le premier est actif. Le second est expérimental. L'ablation chrono retire 0,009 point en moyenne, IC contenant zéro. |
| Gains, âge, sexe, discipline, distance et effectif | PMU programme et participants → `extraire_partants`, `features` → capture | Âge/gains/sexe/discipline/distance 1 554 → 2 520; effectif déclaré 1 554 → 2 520 | Actifs. Effectif déclaré distinct de la liste éligible. Ablation sans gain établi. |
| Hippodrome, piste, corde, catégorie et groupe | Métadonnées du programme PMU → `auto_v18`, `parametres_pmu`; Geny → `structurer`, `signaux` | Aptitude hippodrome 0 → 0; forme parcours 0 → 57; forme niveau/allocation 12 → 166 | Chaîne brute en place. Piste et catégorie ne sont pas des variables autonomes. Le niveau Geny est un proxy par allocation. Aucun effet établi. |
| Autostart, position, ligne, recul | PMU → `departs_trot` et `pmu_rows` → capture; forme au départ comparable sur Geny | Mode 397 → 605; position 300 → 508; ligne 120 → 161; recul 926 → 1 684; forme 23 → 49 | Actifs. Distance autostart = mode × distance sur les lignes où le mode est connu. La forme Geny autostart candidate (+0,018) touche 23 lignes, IC [0 ; +0,045]. |
| Ferrures courantes et historiques | Code structuré PMU → `ferrure_normalisee`; Geny → `_historique_contextuel` → capture | Courante 1 554 → 2 520; historique comparable 138 → 319; nombre de comparaisons 50 → 231 | Actives. Les trois variantes de pondération utilisent les mêmes sorties et sont redondantes par construction. Sans la famille ferrures, −0,081 [−0,180 ; +0,027]. |
| Driver, entraîneur et affinité | Identités explicites du partant PMU → noms normalisés; taux lissés par discipline sur labels déjà vérifiés → capture | Driver 255 → 620; entraîneur 161 → 425; tandem 0 → 10; tandem Geny 4 → 75 | Taux PMU actifs. Tandem Geny expérimental. Effet du tandem isolé non établi. |
| Météo et avis | `contextes` → `_valid_context` (URL, date de collecte et coupure); `avisEntraineur` PMU → polarité reconnue → capture | Météo 486 → 686; avis structuré/score expert/info écurie 0 → 0 | Champs actifs, avis sans valeurs utilisables. Le texte éditorial archivé ne fournit pas une polarité homologuée. |
| Crack et Haut potentiel | `profils_partants` sur identité Geny vérifiée et sorties antérieures → Direct et capture ML | 72 → 227 pour chacun | Drapeaux indépendants, présents dans le contrat actif #113. Ablations séparées. Aucun profil Direct positif sur 266 observations attestées de chaque drapeau dans les paires courantes. |
| IPR | PMU + carrières Geny → `ipr` → jalon relu dans Sheets | 28 paires H-2 et 13 H-3 avec les deux références | Observation uniquement. Écart IPR–Direct H-2 −0,214 [−0,500 ; +0,071]. |

L'aptitude hippodrome est comparée par sous-chaîne brute dans `ml_v19.features`,
malgré l'existence d'un normaliseur pour les signaux Geny. Le 29/11 R8C9,
KANTARELLINA CHIC a une carrière Geny horodatée avant le relevé avec
« Lyon-Parilly », tandis que PMU archive « HIPPODROME DE LYON-PARILLY ».
La valeur capturée est absente. Le contrat actif conserve ses valeurs
historiques. Les compteurs imbriqués 30/60/120 j et les dérivés
position/ligne/autostart fournissent des informations qui se recouvrent.
Le rapport JSON distingue les zéros des absences et donne la couverture
individuelle des 64 variables inspectées.

## Prévisions publiées et erreurs

Les archives couvrent 112 courses uniques comparables, du 22 au 29 novembre.
Chaque paire possède les deux empreintes de publication, la relecture Sheets,
le même instant d'observation, les mêmes numéros classés et un podium définitif.
Les versions d'une même course peuvent apparaître dans plusieurs lignes du
tableau. Les comptes ne s'additionnent pas. Un report de départ exige un
certificat ou une preuve archivée du départ original. La publication doit
précéder le plus tôt des deux départs.

| Version | Courses | Direct, moyenne | ML, moyenne | ML − Direct, IC 95 % | Direct 0/1/2/3 | ML 0/1/2/3 |
| --- | ---: | ---: | ---: | --- | --- | --- |
| Courante certifiée | 112 | 1,125 | 1,089 | −0,036 [−0,188 ; +0,116] | 24 / 53 / 32 / 3 | 28 / 49 / 32 / 3 |
| H-2 | 67 | 1,164 | 1,015 | −0,149 [−0,343 ; +0,045] | 13 / 32 / 20 / 2 | 19 / 29 / 18 / 1 |
| H-3 | 34 | 1,235 | 1,029 | −0,206 [−0,471 ; +0,059] | 4 / 18 / 12 / 0 | 10 / 14 / 9 / 1 |
| H-1 historique | 1 | 0 | 0 | effectif insuffisant | 1 / 0 / 0 / 0 | 1 / 0 / 0 / 0 |

Parmi les 212 certificats courants, les 100 exclusions comportent 39 listes
classées différentes, 38 relectures Sheets non prouvées et 23 podiums définitifs
non prouvés. Exemple du 22/11 R11C1. Le Direct ne classe que trois chevaux
sur les huit éligibles, quand le ML en classe huit. Les rejets de jalons
incluent aussi des départs discordants sans preuve originale.

Sur 112 courses, Direct et ML classent respectivement le gagnant dans leur
TOP3 52 et 46 fois et en tête 21 et 23 fois. Le 22/11 R11C4, les deux proposent
4–2–1 face à 3–5–9 et manquent KING EVOLUTION. Sur 77 relevés de marché complets,
les favoris PMU obtiennent 1,494, le Direct 1,156 et le ML 1,039. Sur ces mêmes
relevés, 116 places du podium sont occupées par des chevaux hors des trois
favoris. Le Direct en manque 90 et le ML 97.

Sur les archives où tous les partants ont un historique complet au relevé,
le Direct obtient 1,364 contre 0,909 pour le ML (11 courses); sans historique
complet, 0,975 contre 1,025 (40 courses). Les quatre courses avec un tandem
disponible donnent 1,00 contre 0,50. La ferrure courante est présente pour
tous les partants des 112 paires. La ferrure historique est disponible pour
quelques partants sur 45 courses et pour tous sur 6. Ces segments diffèrent
par hippodrome, discipline et date. Les écarts sont descriptifs. Le détail
JSON contient l’âge des captures Geny en jours, les manques par course,
les données de chacun des 0/3 à 3/3 et les segments par hippodrome et discipline.

## Rejeu et calibration

Sur 296 captures, 187 courses ont un podium définitif, une capture PMU
antérieure au départ et des preuves temporelles admissibles. 105 arrivées
admissibles dans le cycle historique n'attestent pas le podium définitif.
Quatre autres captures ne satisfont pas le contrat d'entrée. Sept blocs
journaliers de test couvrent 111 courses, du 23 au 29 novembre. Tous les
partants d'une course appartiennent à un seul jeu dans chaque bloc.
L'apprentissage n'utilise que les labels connus avant la première capture
de validation, et l'ajustement du calibrateur n'utilise que les labels de
validation connus avant la première capture de test. Les modèles et
variantes sont déclarés avant le rejeu. Aucun classement archivé n'est
recalculé ni remplacé.

| Candidat fixe | Courses | TOP3 moyen | Gagnant dans TOP3 / en tête | Écart à la logistique, IC 95 % | Brier après calibration sur validation |
| --- | ---: | ---: | ---: | --- | ---: |
| Logistique de référence | 111 | 1,063 | 41 / 14 | 0 | 0,1780 |
| Contrat actif réentraîné | 111 | 1,045 | 40 / 14 | −0,018 [−0,045 ; 0] | 0,1781 |
| Logistique + cinq signaux Geny | 111 | 1,027 | 40 / 14 | −0,036 [−0,090 ; +0,018] | — |
| CatBoost PairLogit | 111 | 1,117 | 46 / 17 | +0,054 [−0,072 ; +0,189] | 0,1785 |
| LightGBM LambdaRank | 111 | 1,009 | 43 / 15 | −0,054 [−0,207 ; +0,099] | 0,1747 |

Sur les 41 courses où l'instant de capture coïncide avec une paire
authentifiée, le Direct obtient 1,073, le ML publié 0,976, l'hybride par
rangs 1,098 et CatBoost 1,098. L'écart de l'hybride face au Direct est
+0,024 [−0,171 ; +0,220]. L'hybride forme PMU + ML obtient 1,200 sur
95 captures, contre 1,084 pour la forme PMU du même relevé
(+0,116 [−0,032 ; +0,253]). Les Brier, log-loss et courbes de fiabilité
décrivent la calibration hors échantillon de ce rejeu. Aucune probabilité
de podium n'est publiée ou qualifiée pour le service.

## Observation et retour arrière

Le candidat logistique déjà figé (`1c608ef9…`) totalise 34 paires attestées
avec podium définitif, complètes à 90,71 %. Il obtient 0,941 contre 0,824
pour le Direct sur cette cohorte. L'écart est de +0,118 [−0,147 ; +0,353].
Le dernier rapport de maturité sauvegardé date du 28/11. Le recalcul
inclut les certificats du 29/11. Le seuil de préproduction de 30 paires
est atteint sur ce stock. La preuve de production exige toujours 100 paires,
300 courses et 3 000 observations qualifiantes, 90 % de complétude et une
borne basse strictement positive. Les chiffres de préproduction restent
150 courses, 1 500 observations, 30 paires et 80 %.

Le code ML lit le feu vert de recette #127 depuis
`pilotage/autorisation-promotion-ml.json` et l'archive avec la preuve
d'admission. Ce fichier doit être versionné avec une preuve GitHub de
recette, après stabilisation réelle. Les champs attendus sont `ticket`
(127), `stabilise` (vrai), `validee_utc` (date avec fuseau) et `preuve`
(lien GitHub du dépôt). Le fichier est absent pendant la recette.

Une promotion conserve l'empreinte de l'éventuel dernier modèle validé.
Après promotion, les deux versions sont évaluées à chaque relevé certifié
sur les mêmes partants. La surveillance compare la complétude à celle de
l'entraînement et contrôle les pertes par blocs prospectifs disjoints de la
taille déjà définie pour la production. Une borne haute strictement
négative déclenche le retour à la version précédente vérifiée par SHA-256.
La décision est sauvegardée avant le changement de version et interdit
la réactivation automatique du candidat révoqué. En l'absence de version
précédente validée, le Direct reste disponible. Les indicateurs sont
repris dans la section existante « Maturité ML » de Data Quality & KPI
et du registre actuel Streamlit.

L'entraînement courant reste une réestimation déterministe déclenchée
par ajout de données admissibles ou changement de contrat. Il déduplique
les calculs par empreinte et conserve les versions archivées. CatBoost et
LightGBM restent des dépendances du rejeu local. L'expérience ne requiert
aucun relevé Sheets ni appel PMU/Geny.

## Reproduction

Depuis la racine du dépôt, avec les deux checkpoints extraits et les
dépendances de `requirements-ml.txt` installées. Les deux dépendances
facultatives sont `catboost==1.2.8` et `lightgbm==4.6.0`.
L'essai utilise une graine 42, 100 itérations/arbres, une profondeur de 4
pour CatBoost et 15 feuilles pour LightGBM. Les variantes de Geny sont
testées seules et ensemble. Le rapport JSON contient les coupures, les
effectifs, les motifs de rejet et les versions des dépendances.

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python -m scripts.audit_industrialisation_ml \
  --cache /chemin/pmu-data-29 --revision adbd1d732c19b51120ddedfda1ad83c905ec2c2c \
  --arrete 2026-11-29T19:46:11Z \
  --cache-reference /chemin/pmu-data-26 --revision-reference 82e2ac2621f913a4e89b26d094b941141ce5cb30 \
  --arrete-reference 2026-11-26T16:57:38Z \
  --ranker catboost --ranker lightgbm --sortie /tmp/audit-pmu-ml.json
```

## Complément au chantier ML · qualification des critères

La matrice précédente, les contrats `ACTIVE_FEATURES` et `CANDIDATS` et
la partie `qualite_criteres` du rapport JSON couvrent 84 variables archivables.
Le JSON indique aussi les champs effectivement déclarés par le pointeur du
modèle actif et leur couverture lors du dernier apprentissage. La section
Streamlit **Qualité des critères prédictifs** regroupe 30 critères. Elle utilise
les onglets existants « Data Quality & KPI » et « Historique qualité ».
Le tableau conserve une ligne par critère avec son taux, le dénominateur et le
détail des états dans la description. Sélectionner « Relevés historiques » pour
afficher l'évolution des mesures enregistrées chaque jour. Les observations
passées dans Sheets sont conservées.

| Famille | Acquisition, qualification et usage |
| --- | --- |
| Ferrures | Le flux participants PMU passe par `extraire_partants` et `qualifier_ferrure`. Un code inconnu est invalide. L'absence d'une déclaration de déferrage n'est ferrée que selon la convention PMU déjà sourcée. Geny conserve le code structuré par performance, avec prévention des confusions « PP » piste et « Da » nom propre sous #91/#92/#153. La comparaison historique demande un rapprochement daté. Le Direct contextuel et le ML actif réutilisent ces données. |
| Intervenants et tandem | Les identités proviennent des champs driver/jockey et entraîneur PMU. `scores_intervenants` exploite les labels connus au relevé, la même discipline et les identités explicites. L'affinité demande un identifiant de cheval, un nom cohérent et un driver apparié. La variante Geny #126 reste candidate. Les archives sous #134/#138 déterminent la disponibilité des identités. |
| Autostart et recul | `departs_trot` transforme le mode déclaré, `placeCorde` et `handicapDistance`. La voie candidate reconnaît également les codes PMU composés. La ligne exige une capacité documentée et une position cohérente. Une position est non applicable pour un départ volté attesté. Un recul nul avec mode inconnu reste à vérifier. Le Direct expérimental « même mode » et le contrat ML actif conservent leur logique. |
| Chronos et hippodrome | Les réductions Geny comparables exigent discipline, hippodrome, distance et dates compatibles. Le rapprochement expérimental utilise le libellé d'hippodrome canonique, refuse les sorties contradictoires et n'exploite que l'archive Geny liée avant le départ. `aptitude_hippodrome_normalisee` rejoint le rejeu candidat. Le contrat historique sert de référence. |
| Catégorie, niveau et piste | Le programme PMU collecte `categorieParticularite`, conditions, parcours, corde et surface. Le numéro d'ordre du texte hippique peut différer de RnCn. L'intitulé exact normalisé de la course valide le bloc descriptif de Groupe/Classe. Une autre épreuve citée dans les conditions est ignorée. Le niveau et le parcours corroborés sont encodés en indicateurs binaires pour le candidat. La catégorie brute, la corde et la surface sont tracées avec le programme. |
| Disqualifications | Le candidat réemploie la liste de codes explicites de `profils_partants`, y compris D et Dpg. Arrêté et distancé ne sont pas imputés comme disqualification. Un statut ambigu ou un ensemble de sorties insuffisamment documenté laisse la variable vide. |
| IPR | Contrôle des jalons IPR déjà relus, de leur fenêtre et de leur preuve Geny. Une occurrence par partant au dernier jalon certifié de la course. Appariements IPR/Direct/ML dans le bilan prédictif existant. |
| Crack et Haut potentiel | Les règles #101/`profils_partants` exigent une identité et des sorties documentées avant départ. Les profils sont hors périmètre pour le monté. Un résultat négatif calculé vaut zéro. Une preuve insuffisante demeure non vérifiée. Les signaux et leurs ablations restent indépendants. |

Les six états sont qualifié, non applicable, absence prouvée, non collecté,
invalide et non vérifié. Les captures anciennes qui ne distinguent pas la cause
d'une valeur manquante restent « non vérifiées ». Pour les critères Geny, la
fraîcheur affichée est l'âge de la preuve au relevé. Pour les valeurs PMU
directement capturées, le contrôle vérifie la fenêtre d'observation. Les
historiques anciens ne donnent pas toujours une date de source pour chaque
composante. L'IPR a sa propre population et les mesures de qualification
des captures ML incluent les fiches pré-départ indépendamment de la présence
d'une arrivée. Les compteurs diffèrent donc de ceux de maturité supervisée.

| Mesure attestée | 26/11 (1 804 observations ML) | 29/11 (2 559 observations ML) |
| --- | ---: | ---: |
| Ferrure courante | 1 804 | 2 559 |
| Ferrure historique comparable | 191 | 321 |
| Chronos comparables | 44 | 100 |
| Affinité cheval–driver | 0 | 10 |
| Historique Geny vérifié | 277 | 452 |
| Crack qualifié / Haut potentiel qualifié | 110 / 110 | 229 / 229 |
| IPR avec score et preuve Geny, sur ses jalons certifiés | 104/183 partants sur 15 courses | 253/514 partants sur 40 courses |

Sur 416 relectures Geny appariées par identifiant, URL et date d'extrait,
le diagnostic du parser retrouve **268 aptitudes hippodrome**, contre 0 dans
les champs figés. La discipline et le départ proviennent du relevé. Le
libellé du site provient du programme durable, dont certaines éditions
sont postérieures à la capture. La comparaison sert à corriger le mapping.
Le compte de disqualifications reste documenté sur 387/416 cas, contre 416
valeurs numériques dans le champ ancien. Les 29 autres cas sont écartés de
cette variante faute de preuve suffisante. Sur 330 fiches programme auditées,
172 classes, 14 groupes et 111 parcours sont interprétables. Les codes
composés confirment l'autostart, dont la couverture reste à 72 courses dans
ce lot, où le texte l'indiquait déjà. La reprise s'effectue en lecture seule
sur les archives et, pour les prochains relevés, via les liens et captures
Geny disponibles dans la chaîne existante. Les archives et scores figés
gardent leur empreinte.

Sur les 111 courses hors apprentissage, retirer la ferrure courante coûte
0,081 cheval du podium par course (IC 95 % [−0,180 ; +0,018]). Retirer le
tandem laisse le résultat inchangé. Retirer le compte de disqualifications
coûte 0,009 [−0,045 ; +0,018]. Le rapport détaille les ablations du chrono,
de la ferrure historique et des autres familles. Les nouveaux champs exigent
des observations horodatées en apprentissage et en test. Leur contribution
reste indéterminée sur ce checkpoint, et ils sont intégrés au protocole
expérimental. Le Direct et le modèle en service gardent leur contrat.
Les cotes restent un comparateur externe.

L'option `--diagnostiquer-archives` du script de reproduction relit
`historiques`, `historiques_partiels` et `historiques_versions` du même
checkpoint. Le classeur réel et la collecte restent hors de cette mesure.
La recette d'intégration couvre le passage d'une capture à Sheets simulé,
la relecture des valeurs, l'idempotence, l'historisation quotidienne et
le rendu Streamlit. La fenêtre de production existante détermine la
publication du premier relevé réel.
