# Recette de production des tickets #127 et #134

Les décisions du 27 novembre 2026 s’appliquent à tous les lots. Les prévisions pré-départ et leurs certificats restent datés et immuables. Les rapprochements restent dus 30 minutes après la dernière course maintenue de chaque réunion.

[Décision #127](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/issues/127#issuecomment-7215161963) · [Décision #134](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/issues/134#issuecomment-7215162632)

## Référence avant refactorisation

Les runs créés du 25 novembre au 27 novembre, jusqu’au contrôle du 27 à 09 h 53 UTC, comptent 48 exécutions, 45 succès et trois échecs. Les trois échecs sont localisés à la certification PMU. Le run du 26 à 14 h 23 UTC a écrit dans Sheets et a signalé huit jalons de course en retard et un jalon de réunion en retard. Aucune annulation n’est enregistrée dans ce périmètre.

- Les 20 jobs PMU observés démarrent en médiane 3 s après la création du run, au plus en 7 s. L’intervalle maximal entre deux créations PMU est de 7 h 58 min 31 s, le 26 entre 04 h 33 et 12 h 32 UTC. Les événements absents ne permettent pas d’établir la cause des crons manqués.
- Les 15 jobs historiques durent en médiane 7 min 54 s, au plus 16 min 14 s. Le verrou de production couvre alors les accès Geny, les attentes de cadence, les checkpoints et les écritures Sheets.
- Le registre affiche 262 arrivées vérifiées pour 251 courses de référence avant le premier déploiement. Les numérateurs proviennent de Résultats & Analyse, tandis que l’ancien dénominateur provient uniquement de Courses & Prévisions.
- Le bilan nocturne du 27 à 03 h 06 UTC confirme dix carrières, 734 performances et 110 requêtes Geny, dont 10 documents et 20 fetch. Le cache HTTP a servi 520 ressources. Le passage du 26 comptait 550 requêtes pour neuf carrières et 459 performances. Ces passages réels portent sur des cohortes différentes et précèdent cette refactorisation.
- Le bilan du 27 compte 1 362 cibles complétées sur 2 584 et 749 contextes distincts sans ID, dont 693 avec course et 56 sans course. Ces deux catégories signifient absence de preuve locale. Elles ne prouvent ni une recherche négative ni une fiche inaccessible.
- Les 20 cibles restantes du lot fixe ont chacune un ID recensé et une URL candidate. L’état durable ne contient pour elles ni carrière complète, ni motif d’échec constaté, ni délai de reprise. Dans la file nocturne, la priorité du lot venait après la disponibilité d’un lien déjà vérifié et l’urgence du départ. La nouvelle priorité s’applique après les partants protégés J/J+1 et avant les autres carrières du stock à identité connue.

[Historique Actions](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions) · [Run de certification en retard](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45838605938) · [Bilan nocturne](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/95ecbee82f53d268228f1ae2d1bbe42315b41f14/rattrapage_historiques/bilan.json)

## Obligations suivies

| Obligation | Déclencheur | Entrée et exécution | Preuve et reprise |
| --- | --- | --- | --- |
| Programme PMU J/J+1 | Cycle global, préparation nocturne ou actualisation légère du programme J | Programme PMU horodaté, partants si nécessaires à la préparation | Programme et diagnostic durables. Reprise au prochain tick. Secours si la fraîcheur du programme J atteint 30 min |
| H-3/H-2 et non-partants | Deux échéances quotidiennes calculées sur le premier départ retenu P1/P2 | Partants PMU observés, calcul Direct et ML avec les données disponibles | Relecture Sheets, version gelée, retard mesuré en secondes. Les retraits donnent lieu à une actualisation avant le départ de la course |
| Arrivées H+30 | Dernière course maintenue de la réunion +30 min | Inventaire confirmé et arrivée officielle PMU | Certificat de rapprochement et relecture Sheets, puis reprise d’un incomplet même si la date a changé |
| Identités et historiques Geny | Passage incrémental, puis créneau de stock | Partants J/J+1 prioritaires, index et liens validés, puis carrières et ferrures | Délais persistants, réserve partagée, refus 403/429 et Retry-After, checkpoint de capture avant publication |
| Publication Geny de jour | File durable du passage incrémental indépendant | Dernière révision pmu-data, écritures sous le groupe commun à tous les writers Sheets | Contrôle des clés et de la relecture. Reprise de la capture au passage suivant, y compris sous cooldown Geny |
| Publication globale PMU | Cycle global | Courses & Prévisions et Résultats & Analyse | Relecture des preuves PMU puis KPI. Le chemin manuel préserve la consolidation historique |
| Modèle ML et IPR | Cycle de résultats et règles de maturité existantes | Prévisions produites à partir de preuves datées et cotes informatives séparées | Preuves de révision et de promotion. Le programme et les arrivées restent traitables si l’installation ML échoue |

## Mesures et recette

| Mesure | Avant | Après |
| --- | ---: | ---: |
| Écriture d’un fichier depuis un snapshot de 10 766 fichiers, trois essais locaux par variante, médiane | 3,47 s | 1,12 s |
| Résolution locale de l’association course Geny dans la préparation de 179 partants sur 15 courses, même snapshot et rapport identique | 179 appels | 15 appels |
| Dénominateur des arrivées, recalculé sur le même snapshot pmu-data du cycle PMU du 27 | 269 | 287 |
| Arrivées vérifiées sur ce snapshot | 262 | 262 |

La recette hors réseau couvre une collision jalons/arrivées, deux jours virtuels, un trou de six heures dans les ticks, une course annulée, un ex æquo, le refus d’une certification sans relecture, une panne Sheets puis la reprise sans acquisition, le cooldown et l’idempotence. Les tests Git reproduisent deux producteurs partant du même état, une avancée distante pendant le push et un conflit sur le même chemin.

Le run PMU pilote du 27 confirme l’écriture pmu-data, la synchronisation Sheets, la certification et la consolidation des KPI. La lecture directe de Résultats & Analyse confirme les huit arrivées de Vincennes du 24 novembre. Les scores ML relus de R3C6, R3C7 et R3C8 sont 0, 0 et 2 sur 3.

Le passage indépendant du 27 a validé cinq carrières en 86 requêtes Geny, sans 403 ni 429. Le job Sheets a relu les cinq carrières et leurs 165 nouvelles performances, sans erreur ni publication restante dans la file incrémentale. Le registre affiche 39 097 performances après ce passage.

[Run PMU pilote](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45978869432) · [Premier run Geny après changement des index](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45979321774) · [Passage Geny indépendant](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45980746217) · [Résultats publiés](https://docs.google.com/spreadsheets/d/1BjzDzC6NsLRMax2XjrCIcCIIgz6hyCJ1YTWOa5hiGLo/edit#gid=810005)

## Déploiement et retour arrière

La PR #137 fournit la base de publication Git. La PR #139 ajoute le chemin indépendant de jour derrière le paramètre manuel acquisition_independante. Après recette réelle, ce chemin est activé par défaut pour les crons de jour et les relais PMU de jour. La variable GENY_ACQUISITION_INDEPENDANTE à false redonne le chemin historique aux déclenchements automatiques. Revert des commits par ordre inverse en fenêtre calme si nécessaire. Les anciens instantanés pmu-data et les captures en attente utilisent le même schéma.

Les accès manuels et le stock nocturne conservent la sérialisation historique. L’observation de deux journées réelles, la couverture intégrale de l’échantillon comparatif Geny et la mesure du respect des objectifs de service restent nécessaires pour clôturer les tickets. Les domaines de recherche Geny soumis à autorisation gardent les contrôles existants. Aucun résultat nominatif n’est déduit de l’absence de preuve locale.

## Reprise du 27 novembre après la PR #142

La branche `fix/127-134-138-autonomie-supervision` et la [PR #143](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/pull/143) reprennent le travail après `f202852e` et la suppression du workflow de migration dans `cecc2239`. Les cinq fichiers actifs conservent leur chemin et les clés de jobs de validation restent identiques. La migration de structure du 24 novembre a été appliquée et relue. Son ancien point d’entrée a été supprimé. Les parseurs, le contrôle de schéma et la recette historique restent disponibles. [Preuve de migration](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45434020426)

Le 27 novembre, le cycle global a été relu à 11:27:26. À 14:16, cette preuve avait environ 2 h 49. Le cycle de 13:04 a publié les jalons, et Geny a poursuivi son acquisition et sa publication. Lorsque les jalons étaient dus, l’exécution choisissait le chemin ciblé. Même lorsqu’elle commençait en mode global, l’actualisation du programme pouvait réduire le périmètre aux jalons et empêcher l’acquisition de J+1. Le global conserve désormais son périmètre et les courses de jalon sont placées en tête du calcul. Le secours du workflow incrémental peut demander le global dès son échéance, sous les gardes existantes de relai et de dédoublonnage. [Cycle global](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45982023309) · [Cycle jalons](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45995585816)

Les preuves de relecture de `Courses & Prévisions` et `Résultats & Analyse` sont persistées séparément avant la certification. Le global progresse seulement après une acquisition fraîche de J et J+1 pendant le cycle et la confirmation des deux publications. Le rapprochement garde la règle du dernier départ de chaque réunion +30 minutes. Son checkpoint et ceux du jalon, de l’arrivée observée et de la dernière publication PMU sont indépendants.

Le passage Geny nocturne de rattrapage est programmé dans le workflow 03, aux minutes 27 et 57 de 21 h à 07 h, heure de Paris. Le workflow 02 garde la priorité des partants et traite sa file incrémentale aux minutes 12 et 42. Le passage de rattrapage revalide son budget avant et après l’installation du navigateur, puis applique les gardes métier et le cooldown déjà partagés. Le verrou d’écriture Sheets reste commun. GitHub peut retarder ou omettre un tick. Les échéances PMU, les preuves durables et le relai de secours pilotent la reprise au passage suivant.

### Mesures

| Contrôle | Résultat |
| --- | --- |
| Trois heures consécutives avec jalons dus | 3 cycles globaux sur 3 avec acquisition J/J+1 et checkpoint indépendant dans la recette. L’ancien chemin ciblé ne lançait pas J+1. |
| Panne Sheets sur le périmètre Résultats | Le jalon relu reste certifiable. Le global et les rapprochements sans preuve reprennent au passage suivant. |
| Identités, 30 cibles avec ID dans le stock | 28 confirmations locales, 2 sans preuve suffisante. |
| Identités, 30 cibles sans ID dans le stock | 2 confirmations locales, 28 sans tentative établie. |
| Dernier passage nocturne archivé | 10 carrières complètes et 734 performances, 110 requêtes réseau et 520 ressources servies du cache. |
| Comparaison des passages nocturnes des 26 et 27 novembre | 61,1 puis 11,0 requêtes par carrière. Les chevaux diffèrent. Cette comparaison décrit les passages observés. |
| Stock et lot de référence | 1 362 cibles complétées sur 2 584. 76 cibles publiées sur 96. 749 contextes distincts sans preuve locale, dont 693 avec course et 56 sans course. |

Les deux échantillons suivent un ordre déterministe par SHA-256 de `2026-11-27#134/<clé cible>` dans chacun des deux groupes du checkpoint `3744b0e5`. Ils mesurent les preuves d’identité disponibles hors réseau. Le pilote en ligne à cohorte identique et le contrôle des 20 carrières restantes restent nécessaires pour conclure sur le gain HTTP et la couverture. [Checkpoint mesuré](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/3744b0e57089b5683a3629e593b3f909c779bc13/rattrapage_historiques/bilan.json)

### Registre et horaires

`PMU_DATA` présente l’état, le dernier checkpoint, la prochaine échéance théorique, la mesure, la fraîcheur, le motif et la source. `Referentiel_pmu_data` fournit deux vues filtrées, Courses et Chevaux. Une ligne cheval correspond à un ID Geny confirmé, un ID PMU disponible ou, en l’absence d’identifiant, à un contexte stable. Le moteur existant compare les identités et les signatures sportives avec les performances effectivement relues dans Sheets. Les preuves sont issues notamment du mapping de courses, des manifestes, des recherches d’identité, de la résolution par course et des archives de réconciliation déjà consommées par le moteur. Les vues se reconstituent depuis ces sources et sont contrôlées après écriture sous le verrou Sheets.

La référence commune est `Europe/Paris`. Le format de consultation est `JJ/MM/AAAA HH:mm:ss`. Les échanges et preuves gardent un instant avec fuseau. Pour le passage Geny signalé à 14:26, GitHub indique une fin à 13:26:50 Paris et la file durable un dernier contrôle à 13:26:43 Paris. Ces sources concordent. L’écran ou le journal qui a affiché 14:26 n’est pas disponible, donc la cause exacte de cet affichage reste indéterminée. Le contrôle distingue explicitement un horodatage réellement futur d’une conversion normale. [Run Geny](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/45997371859) · [File durable](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/3744b0e57089b5683a3629e593b3f909c779bc13/collecte_incrementale/etat.json)

### Validation et retour arrière

```sh
git fetch origin
git switch --detach origin/fix/127-134-138-autonomie-supervision
python -m unittest discover -s tests -p 'test_*.py'
python -m unittest discover -s dashboard -p 'test_*.py'
```

Les tests de persistance vérifient les écritures concurrentes disjointes, la reprise d’une avance distante et le conflit explicite sur un même fichier. Après intégration, observer deux journées réelles et les créneaux nocturnes. Vérifier le dernier global, les jalons, le rapprochement de chaque réunion, la relecture des deux vues et les KPI Streamlit avant toute clôture. Un revert du code rétablit l’ordonnancement antérieur. Les checkpoints et les onglets déjà alimentés restent consultables. Le workflow 04 fournit l’audit et la sauvegarde vérifiée pour la migration des formats Sheets.

### Premier passage après déploiement

Le cycle du 27/11/2026 a acquis le programme J à 15:06:05 (6 courses) et J+1 à 15:06:34 (9 courses), puis a certifié le global à 15:07:00, heure de Paris. Il a certifié le H-3 de R1 à temps et le H-2 de R5 avec 12 minutes de retard. L’échéance de R5 était à 14:55, avant le lancement. Le statut global Actions rend ce retard visible. Le checkpoint global et celui des jalons ont avancé après relecture. [Cycle réel](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46012744993) · [Checkpoint](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/72165c73/orchestration/production_etat.json)

La synchronisation a relu 20 lignes de supervision et 3 866 lignes de référentiel, dont 303 courses et 3 563 lignes cheval. La lecture directe des deux onglets a vérifié les formats natifs et les statuts des trois chevaux du #138. LOVELY JENILOU et LACIENDA FLASH ont respectivement 33 et 35 performances. L’AMIRAL TURGOT est identifié sous le 2816916 et sa carrière reste à publier. [Classeur](https://docs.google.com/spreadsheets/d/1BjzDzC6NsLRMax2XjrCIcCIIgz6hyCJ1YTWOa5hiGLo/edit)

La PR #144 permet la consolidation des KPI après une publication relue et un jalon tardif dûment signalé. Elle aligne aussi la seconde affichée dans Sheets sur Streamlit, à partir de l’instant technique d’origine. Les deux journées complètes des 28 et 29 novembre feront l’objet du bilan prévu dans la surveillance indépendante existante le 30 novembre. [PR #144](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/pull/144)

## Reprise du 28 novembre, tickets #127, #134 et #138

La branche de reprise du 27 novembre `checkpoint/127-134-138-2026-11-27` conserve les trois commits de cette étape. L’activation de l’acquisition Geny et la projection des KPI ont été intégrées par les PR #142 et #143. Le point de départ de cette reprise est `6b27158a`, fusion de la PR #146 sur les preuves d’arrivées. La référence de déploiement pour le bilan des 28 et 29 reste `e700ac1c` (#143).

Le rapprochement a été rejoué hors réseau avec les index et programmes archivés du 21 au 27. Sur le programme actif, 102 confirmations, 13 absences de correspondance fiable et 2 ambiguïtés pour 117 courses. Sur l’inventaire élargi, 127 confirmations, 172 absences de correspondance fiable et 2 ambiguïtés pour 301 courses. Vincennes R1C7 du 27, dans l’inventaire, correspond à Geny 1700512 par nom fort, date et hippodrome. Le code R/C Geny n’était pas documenté. Ce contrôle mesure la couverture locale des index et ne qualifie pas les chevaux.

Vincennes R1C7, départ annoncé à 21 h 48 Paris. L’archive Direct comporte 7 scores sur 8, dont 2 utilisant respectivement 4 et 5 sorties au monté. L’instantané ML comporte 3 carrières capturées à temps sur 8. La carrière d’IDUNN contient 88 sorties à l’attelé. Aucun résultat au monté admissible ni score Direct n’a été établi pour ce cheval. Les cinq autres identités restent sans preuve locale pour cette observation. Les prévisions gelées et leurs scores ne sont pas recalculés.

Le recensement manuel d’un hippodrome inclut les courses éligibles archivées sorties du programme actif et exclut les annulations. Pour Vincennes le 27, le contrôle d’entrée couvre ainsi 8 courses et 106 déclarations, dont 2 non-partants, contre les 5 courses restantes au programme actif. La collecte reste soumise aux gardes PMU, à la cadence et au délai Geny.

Direct et le ML actuel transmettent désormais l’âge et l’ID PMU au rapprochement. Une carrière complète ou partielle à l’identité vérifiée doit provenir d’une capture Geny horodatée au plus tard à l’observation. Une version archivée admissible peut servir quand les versions courantes sont indisponibles à l’observation. La recette teste un homonyme, une capture future exclue et l’utilisation d’une ancienne capture par les deux moteurs. La restitution `PMU_DATA` répare au besoin le format des cellules relues, de façon ciblée. Les nouvelles lignes du référentiel reçoivent les formats natifs de date.

Lecture du 28 à 18 h 34 Paris, à partir de la vue calculée à 16:36:28. Le dernier global certifié était 16:28:59, le programme J a été acquis à 16:25:43. Le dernier passage incrémental a observé 154 requêtes pour 12 carrières, la publication a relu 95 performances et comptait 6 synchronisations en attente. Le dernier lot nocturne comptait 1 366 cibles complétées sur 2 584 et 76 publications sur le lot fixe de 96. Le registre affiche 277 arrivées vérifiées pour un périmètre de 316 courses. Le référentiel confirme 33 performances pour LOVELY JENILOU (2802343), 35 pour LACIENDA FLASH (2805504) et une identité vérifiée pour L’AMIRAL TURGOT (2816916), avec 0 performance publiée.

Restent à documenter avant clôture le bilan des 28 et 29 et le respect des objectifs de déclenchement, la comparaison Geny à cohorte identique, les preuves des cinq identités de R1C7, les 20 publications du lot et la carrière de L’AMIRAL TURGOT. Les commandes de reprise et les références figées ci-dessus permettent de poursuivre sans modifier les prévisions pré-départ. [Archives de production](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/tree/1f162fea0766143bab7c105f8c440326b7d2f729) · [Supervision](https://docs.google.com/spreadsheets/d/1BjzDzC6NsLRMax2XjrCIcCIIgz6hyCJ1YTWOa5hiGLo/edit#gid=1) · [Référentiel](https://docs.google.com/spreadsheets/d/1BjzDzC6NsLRMax2XjrCIcCIIgz6hyCJ1YTWOa5hiGLo/edit#gid=2)


## Rejeu du 30 novembre et jalons quotidiens

Le programme acquis la veille à 20 h 45 fixe Nantes R6C1 (P2) à 12 h 15 et Vincennes R1C1 (P1) à 13 h 55, heure de Paris. Quinze courses relèvent de la sélection P1/P2. Seize courses sont attendues aux jalons, dont R6C8. Le seul cycle PMU Actions visible au 30/11 avant 9 h 42 est celui de 1 h 40, sans tâche prévue par le plan. Le dernier checkpoint global est celui du 29/11 à 20 h 46. L’absence de run aux créneaux attendus est constatée. Le motif interne à GitHub n’est pas observable. [Programme archivé](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/761323272c8b114dc98566037f09e31fd703fc12/sources_pmu/programme_2026-11-30.json) · [Run](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46330312609)

| Heure de Paris | Ancien plan avec le programme archivé | Nouveau plan sans certificat préalable |
|---|---|---|
| 9 h 07 | H-3 Nantes, 8 courses | Global |
| 9 h 15 | H-3 Nantes, 8 courses | H-3 quotidien, 16 courses |
| 9 h 37 | H-2 Nantes, 8 courses | H-3 à reprendre, 16 courses |
| 10 h 15 | H-2 Nantes et H-3 Vincennes | H-2 quotidien, 16 courses si H-3 a été relu |
| 12 h 16 | H-2 Vincennes, 8 courses | Rattrapage limité aux 15 départs encore ouverts, selon les preuves existantes |

Le code précédent ouvrait chaque fenêtre 55 minutes avant son échéance et fermait H-3 à l’ouverture de H-2. À Nantes cette bascule tombait à 9 h 20. Un premier passage à 9 h 37 abandonnait donc H-3 alors que toutes les courses étaient encore ouvertes. Une fois la première course partie, le plan ignorait aussi les départs suivants de cette réunion. Le verrou commun avec Geny constituait un risque de contention. Les traces disponibles ne relient aucun blocage de ce verrou au créneau manqué étudié.

Le contrôle toutes les cinq minutes charge les seules données du plan et lance un cycle complet uniquement lorsqu’une obligation est due. Le cycle replanifie sous le verrou. Les collectes cèdent à l’approche des jalons. Les rapprochements continuent à partir du dernier départ de chaque réunion +30 min. Les tentatives fraîches sont conservées dans PMU_DATA pour reprendre la relecture ou l’écriture Sheets sans recalcul ni doublon. Une version certifiée est horodatée à la relecture. Le seuil de ponctualité opérationnelle est de cinq minutes après l’échéance, tandis que le retard exact reste visible. Passé le départ d’une course, toute absence de preuve demeure visible. Si les deux jalons sont dus, H-2 devient prioritaire après une tentative H-3, ou à l’approche immédiate du premier départ encore ouvert.

## Production du 30 novembre et recette de sept journées

Le premier départ P1/P2 de Nantes R6C1 à 12 h 15 Paris fixe les deux échéances pour 16 courses. Le programme métier compte 15 courses P1/P2. Une course supplémentaire de trot dans une réunion suivie entre dans le périmètre des jalons. [PMU_DATA](https://docs.google.com/spreadsheets/d/1BjzDzC6NsLRMax2XjrCIcCIIgz6hyCJ1YTWOa5hiGLo/edit#gid=1)

| Obligation | Échéance Paris | Exécution et preuve |
| --- | --- | --- |
| H-3 | 09:15:00 | Demande manuelle à 09:49:38 et début du job à 09:49:42. Sheets relu à 09:51:16. 16 paires certifiées, 2 176,366 s de retard. Le run échoue au contrôle strict après la relecture. [Run 46385023411](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46385023411) |
| H-2 | 10:15:00 | Demande manuelle à 10:15:59 et début du job à 10:16:03. Sheets relu à 10:17:48,612 et 16 paires certifiées avant 10:20:00. Persistance, KPI et supervision réussis. [Run 46388891581](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46388891581) |
| Global J/J+1 | Cycle horaire de jour | Global dû dans le plan des jalons. Dernière certification à 20:46:33 la veille. Programme J relu à 10:16:49. Aucun programme du 1er décembre dans le checkpoint H-2. [Checkpoint H-2](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/397c6660d3cf959ab817a5607a400d2605547419/orchestration/production_etat.json) |

Le retard H-3 commence avant l’entrée en file. Le dernier run PMU planifié visible avant les deux secours date de 01:40:32 Paris. Le premier secours entre en exécution quatre secondes après la demande. Aucun run Geny ne couvre le créneau H-3 dans le relevé Actions. GitHub ne fournit pas de motif pour les occurrences de cron sans run. Le comportement de l’ancienne fenêtre de calcul a déjà été reproduit par #164. [Historique Actions](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/workflows/pmu-v16.yml) · [Certificat H-3/H-2](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/397c6660d3cf959ab817a5607a400d2605547419/jalons/jours/2026-11-30.json)

Le contrôle quinqueminutal peut réserver le verrou à l’approche d’un jalon. La replanification attend au plus cinq minutes et relit l’heure avant de calculer. Avant le complément H+30 ci-dessous, le chemin prioritaire excluait du passage Sheets les rapprochements dus. Après relecture et persistance, le relais existant peut rejoindre H-2 ou les obligations J/J+1 et H+30. Les rapprochements différés reviennent au plan à partir de leurs échéances et de leur état durable. Le recensement Geny tient compte de son budget de 18 minutes avant d’engager son traitement sous le verrou commun.

PMU_DATA publie la rétrospective de la veille et le compteur de recette. Les rétrospectives dans `pmu-data/qualite/retrospectives/` conservent la provenance du lancement, les étapes, les anomalies de certification, les reprises et la preuve par course relue. Le bilan de la journée passée se déclenche au premier passage éligible après minuit Paris. Un audit en échec est replanifié après une heure, jusqu’à trois tentatives pour cette journée. La première fenêtre complète va du 1er au 7 décembre. Les jours manquants, les interventions non automatiques, les retards de plus de cinq minutes et les preuves incomplètes laissent la recette ouverte. Les reprises de production et de supervision utilisent toujours leur verrou commun.

### Rapprochements H+30 par réunion, complément #127

Le 30 novembre, Nantes R6 avait son dernier départ PMU à 15:45 et son échéance à 16:15, heure de Paris. Vincennes R1 avait un dernier départ distinct à 18:00 et une échéance à 18:30. Le dernier run PMU planifié visible précédait ces échéances (01:40:32). Le rattrapage Geny a demandé un secours à 17:12:49. Le job PMU a commencé à 17:12:56, deux secondes après la fin du job Geny. Le plan a identifié Nantes ; deux acquisitions J/J+1 ont précédé le rapprochement à 17:15:01. Les huit arrivées étaient disponibles et les huit paires H-2 Direct/ML ont été évaluées. La relecture Sheets a eu lieu à 17:15:35. L'absence de création du run à l'échéance explique près de 58 minutes de retard ; le cycle global a ajouté environ 1 min 24 s après la planification sous verrou. Les traces Actions ne donnent pas de motif interne pour l'occurrence manquante. [Relais Geny](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46459111186) · [Secours PMU](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46459244371) · [Nantes, certificat](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/5c36e22f28ed1a0e14d157e1d67dd1e3b3c53729/rapprochements/2026-11-30_R6.json)

Le contrôle existant peut désormais réserver une échéance H+30 imminente. Lorsqu'un rapprochement et le global sont dus, le rapprochement passe en premier. Un jalon quotidien dû conserve sa priorité de calcul et les deux publications sont certifiées séparément. L'acquisition et la publication Geny cèdent aux échéances PMU selon leurs gardes existantes. Le verrou commun protège les écritures Git et Sheets. Les données brutes capturées avant une interruption de publication sont réutilisées puisque la persistance précède la publication. Une réunion partielle est revue au prochain multiple de cinq minutes. Les arrivées déjà rapprochées gardent leurs scores, leur horodatage et la preuve de leur première relecture. Le contrôle Sheets vérifie les résultats visibles avant certification.

Pour chaque journée du **1er au 7 décembre**, la recette rapproche le programme officiel et les archives par date, numéro de réunion et hippodrome. Le relevé par réunion dans PMU_DATA et le bilan durable permettent de mesurer H+30, le premier démarrage, le dernier passage, la relecture Sheets, le retard et la liste des arrivées avec la prochaine reprise. Le contrôle quotidien vérifie la tolérance de cinq minutes au premier démarrage, la complétude après reprise, la provenance des exécutions et la cohérence Sheets/Streamlit. Pour un H+30 dépassé, comparer l'échéance à l'heure de création du run Actions, puis aux heures de démarrage du job, de rapprochement, de fin et de relecture. Le cron GitHub peut livrer des occurrences en retard ou les omettre. Un écart est enregistré même si un secours termine le rapprochement. La dernière clôture est attendue au premier cycle éligible le 8 décembre (Europe/Paris).

Les réunions préparées à J-1 entrent dans la file durable dès la capture de J+1. Une interruption qui couvre toute la journée de course laisse donc une obligation à reprendre. La rétrospective par course est écrite dès la relecture confirmée et persistée avec le certificat, avant les travaux secondaires du cycle.

## Étape 1, relevé du 29 novembre au 1er décembre

| Date de course | H-3 | H-2 | H+30 |
|---|---|---|---|
| 29/11 | Ancien ordonnancement par réunion. À Reims, preuve disponible à 10:19:44 Paris pour une cible de 10:30. | À Reims, aucune certification H-2. Le cycle suivant arrive après le premier départ. | Quatre démarrages tardifs, de 1 h 06 min 26 s à 2 h 11 min 05 s. |
| 30/11 | +36 min 16 s, 16 paires relues. | +2 min 49 s, 16 paires relues. | Nantes R6 +60 min 01 s au démarrage. Vincennes R1 est également hors tolérance dans la rétrospective. |
| 01/12 | +20 min 19 s, 8 paires relues. | +62 min 47 s, 8 paires relues. | Vincennes R1 +6 h 56 min 52 s au démarrage. Huit arrivées ensuite relues. |

Sources, heures de Paris dans le tableau. [Incident 29/11](incident-production-2026-11-29.md) · [Rétrospective 30/11](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/pmu-data/qualite/retrospectives/2026-11-30.json) · [Rétrospective 01/12](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/pmu-data/qualite/retrospectives/2026-12-01.json)

Le 01/12, H-3 était dû à 10:55 et son run apparaît à 11:13:52, soit 18 min 52 s avant même l’entrée en file. H-2 était dû à 11:55 et son secours apparaît à 12:56:26. La certification stricte a signalé les retards malgré la publication des huit paires. Pour H+30, le certificat situe l’échéance à 18:33 et le début à 01:29:52 le lendemain. Le contrôle final a relu 111 partants, huit résultats et 52 629 performances et vérifié la vue Streamlit. Le 29/11, un délai interne d’environ deux minutes sous verrou est documenté séparément. Les données Actions disponibles ne donnent pas la cause des occurrences de cron absentes. [H-3](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46624471390) · [H-2](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46641254280) · [Rapprochement et contrôle](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46779276778)

Le stock de la nuit du 30/11 a démarré à 23:56 Paris sur un budget de 15 minutes. Six carrières de partants ont été validées et 101 lignes ajoutées et relues. À minuit, le bilan de la veille faisait passer le budget restant à zéro sous le motif générique d’échéance PMU. Le rejeu du checkpoint d’origine retrouve le plan `BILAN` à 00:00:25. Avec la nouvelle garde, l’évaluation du plafond à cet instant donne 15 minutes et le passage conserve le solde de son budget initial. Le run n’avait observé aucun 403 ni 429. Le journal applicatif du stock déclarait zéro progression parce qu’il omettait les partants traités dans ce même run. [Run 46531803532](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46531803532) · [Checkpoint](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/tree/b1bc203ff808534b6b357eed5d19e60b17892458)

Le workflow 02 acquiert les historiques et les sauvegarde avant de rejoindre la file de publication. Les traitements de publication gardent le verrou commun. 02 et 03 partagent la cadence Geny et ses délais de reprise. Le passage 03 conserve son verrou de publication pendant le chemin groupé inventaire, collecte et relecture. Le bilan de minuit et les reprises d’arrivées déjà tentées restent à exécuter côté PMU et ne réservent plus toute la capacité Geny nocturne. Une première échéance H+30 et les jalons gardent leur marge. Sans carrière prioritaire admissible, 02 peut transmettre au stock le solde de son passage. Les tests de reprise simulent les données déjà sauvées, une publication qui échoue, un rejeu sans doublon et une mise à jour concurrente de la branche de données.

La fenêtre du 1er au 7 décembre reste ouverte. Le retard du 1er décembre reste consigné, même après relecture. Les nouveaux compteurs de progression commencent au déploiement. La conformité des créneaux futurs se mesure sur les heures des certificats et des jobs effectivement créés.

## Ticket 2 — Exécutions du 1er décembre 2026

Heures Europe/Paris. Le [bilan archivé](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/dfce3725a6cad669e2125177e1b3cc714eb5fb45/qualite/retrospectives/2026-12-01.json) identifie trois cycles globaux certifiés. La liste GitHub Actions contient un seul déclenchement natif PMU pour la journée, à 11 h 13 min 52 s, et des secours bot. Le [rattrapage de 17 h 20](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46689935486) est un `workflow_dispatch` attribué au compte `botbolmoshe-ai`. GitHub ne permet pas de déduire si la demande a été faite à la main. Le job a effectivement ouvert le mode dédié en journée.

| Obligation | Échéance | Preuve |
| --- | --- | --- |
| H-3 Vincennes | 10 h 55 | 8 paires Direct/ML relues à 11 h 15 min 19 s, retard de 20 min 19 s. [Exécution](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46624471390) |
| H-2 Vincennes | 11 h 55 | 8 paires relues à 12 h 57 min 47 s, retard de 1 h 02 min 47 s. [Exécution](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46641254280) |
| H+30 Vincennes | 18 h 33 | Début à 1 h 29 min 52 s le 2 décembre. Les 8 résultats sont relus à 1 h 30 min 17 s, puis le contrôle Sheets et Streamlit confirme 111 partants et 8 résultats. [Exécution](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46779276778) |
| J+1 du 2 décembre | 18 h puis 21 h | Des captures J+1 existent dans les globaux diurnes. Aucun passage à ces deux échéances ni certificat de contrôle du soir. |

Les deux échecs de certification étaient des retards avec publication Sheets réussie. Le [bilan de 6 h 14](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46581493520/job/142416918215) a en revanche échoué sur `ModuleNotFoundError: No module named 'bs4'`. L'absence de créations de runs explique la majeure partie des retards observés. La cause interne des occurrences cron absentes n'est pas exposée par GitHub.

La [PR #171](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/pull/171) fournit la préparation et la relecture J+1, y compris le parcours Streamlit daté. Le présent changement conserve cette base, aligne le global de WF01 sur les créneaux de demi-heure et conserve son contrôle léger toutes les cinq minutes pour les jalons. WF02 opère en journée à :05 et :35. WF03 reprend les créneaux nocturnes avec un premier lot à 21 h 10, après la fenêtre du contrôle J+1. Leur groupe de concurrence commun est acquis par l'ensemble du workflow, publication comprise. Les deux workflows Geny ne se déclenchent plus mutuellement. Si le contrôle J+1 a été manqué ou a échoué, sa reprise peut utiliser le même dossier après minuit jusqu’à 7 h. Le secours WF02 vers WF01 reste réservé à une obligation PMU effectivement due.

Un retard attesté produit une annotation et reste dans la rétrospective. Une publication incomplète continue de faire échouer la certification. Le bilan approfondi s'exécute à la clôture prévue avec ses dépendances et exige la relecture de toutes les réunions attendues. L'apprentissage ML reprend après un rapprochement nocturne publié, en utilisant les contrôles de maturité et de promotion existants.


### Arrêt de la recette le 2 décembre

Le propriétaire a arrêté la recette de sept jours après le bilan du 1er décembre. Le compteur est figé au statut `ARRETEE`. Les rétrospectives quotidiennes et les preuves déjà collectées restent accessibles dans PMU_DATA. La supervision poursuit ses contrôles habituels.
