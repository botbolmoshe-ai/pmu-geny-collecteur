# Collecte des historiques : intégration du pilote à la production

## Processus

Le pilote `test/boucle-historiques-courus` (c08feed) a enregistré 163 historiques
validés et synchronisés. La collecte valide chaque fiche et sauvegarde la capture
à distance avant publication. Le moteur Sheets relit les clés et les valeurs
écrites par lot. La taille du lot est configurable dans `PMU_SHEETS_TAILLE_LOT`
et vaut 8 par défaut.

Le minuteur externe déclenche W02 en journée aux minutes 05 et 35 et
W03 la nuit. W02 commence par recenser les liens publics des chevaux de J
ou J+1 avant de traiter la file. Le plafond de W02 reste de 30 minutes.

Sur main, le signal externe de W01 sélectionne les avis Geny aux minutes 15 et 45
et ZEturf aux minutes 25 et 55, de 7 h à 22 h incluses, heure de Paris.
Le job des avis démarre après le contrôle initial de W01, indépendamment du traitement PMU. Un retard du minuteur peut décaler ou faire manquer un créneau. Chaque source dispose de son propre
groupe de concurrence et de ses propres délais de reprise. Seules les courses
du jour dans les trois heures avant départ sont éligibles. Un passage traite
au plus huit fiches Geny ou six courses ZEturf. Le choix manuel « source »
permet de relancer une seule collecte. Les avis sont sauvegardés sur pmu-data
sans écriture directe dans Sheets.

L’entrée manuelle `publication_seule` rejoue les écritures Sheets depuis Git.
Les recensements ciblés gardent leur échéance dans leur checkpoint et reprennent
au premier passage planifié éligible, après les traitements prioritaires.

Le jour, le workflow **02 — Geny Collecte incrémentale** sauvegarde d’abord
les captures dans sa file durable. Un job distinct reprend cette file pour la
publication Sheets sous le verrou commun. W03 exécute le rattrapage global
sur son créneau nocturne. Aucun des deux ne collecte les avis.

Le cycle global PMU est dû toutes les heures en journée. Les jalons H-3 et H-2,
les arrivées et les acquisitions J/J+1 gardent leurs preuves propres. Le secours
réévalue les tâches dues.

Les budgets de production de référence sont ceux du 2 décembre 2026 au soir.
W01 dispose de 25 minutes de collecte et de 35 minutes au maximum pour le job
principal. W02 et W03 disposent chacun de 30 minutes de collecte par défaut.
Toute modification de ces budgets requiert une nouvelle demande explicite du
propriétaire.

Comparer la couverture du même jour dans la file incrémentale, les preuves
des jalons H-3/H-2 et les publications effectivement relues dans Sheets.
`PMU_DATA` présente les acquisitions et publications par chaîne.
`Referentiel_pmu_data` restitue les preuves de correspondance et l’état
des carrières.

## Dates et actualisation

`pmu-data/collecte_incrementale/etat.json` conserve par cheval :

- `historique_complet_au_utc` : heure réelle de la capture Geny validée ;
- `derniere_performance_date` : date de la dernière performance effectivement extraite ;
- `derniere_course_officielle_utc` : départ de la dernière course dont une arrivée est enregistrée ;
- `derniere_verification_utc` et `prochaine_verification_utc` pour les nouvelles captures ;
- motif d'actualisation, statut de collecte, de synchronisation, erreurs et délai de reprise.

Une ancienne capture est datée à partir de son `extrait_utc`, jamais à partir de
la migration, du commit Git ou de la date de modification du fichier. Une capture
sans date vérifiable reste à vérifier. La consultation affiche la date disponible dans la projection Paris, au format
`JJ/MM/AAAA HH:mm:ss`. L’instant original reste dans la preuve technique.

Un cheval engagé est revérifié après 24 heures, ou après une nouvelle course
officielle. Le rattrapage des courses des sept derniers jours reste possible.
Une fois la dernière course passée effectivement couverte, l'absence de nouvel
engagement évite une consultation quotidienne inutile. Une arrivée non encore
publiée dans la carrière Geny reste `PUBLICATION_GENY_EN_ATTENTE`, retentable
après six heures ; une simple consultation réussie ne prouve pas cette couverture.
Les ferrures historiques manquantes sont retentées après deux heures.

Pour les prochains départs, les carrières manquantes du jour puis du lendemain
passent avant les actualisations et le rattrapage de stock, dès que le profil
PMU et le délai de réessai permettent la collecte. Les liens de courses peuvent être
retrouvés depuis l'index Geny déjà sauvegardé, avec le même rapprochement prudent
que le rattrapage global et sans nouvelle requête au programme. Les liens ambigus
restent non résolus. La pause partagée après 403/429 s'applique également de nuit.

## Reprise et intégrité

La file, les historiques et le journal de production sont sauvegardés sur
`pmu-data` avant Sheets. Une erreur de push arrête le passage ; aucune poursuite
avec une sauvegarde distante non confirmée. Une erreur Sheets ne recollecte pas
Geny : seule la synchronisation est reprise. Les ajouts sont idempotents et les
écritures individuelles dans les lignes de courses se limitent aux métadonnées
de disponibilité de l'historique. Les sélections et les formules de référence en
colonne E des KPI sont préservées.

Les refus 403/429 sur les fiches historiques suspendent les historiques
au moins 20 minutes, davantage si Retry-After le demande. Après un refus,
la cadence passe à 60 secondes jusqu’à trois validations consécutives.
La sauvegarde et la publication consomment ce délai. Une attente longue reporte
l'accès et libère le verrou. Le sous-processus de collecte est borné à 240 secondes.
Les bilans enregistrent les requêtes HTTP Geny, les refus, les délais et les
carrières validées et publiées par heure de passage.

Un historique partiel ou dont des performances ont disparu ne remplace pas le
complet existant. Les captures remplacées sont archivées sous
`historiques_versions/<id>/`. Une différence de contenu inexpliquée reste à
contrôler, même si le site annonce le même nombre de courses.

Les manifestes de courses sont reconstruits sans réseau lorsque toutes les
identités nécessaires sont connues. Les noms ambigus et les liens non résolus
restent explicites. Les fichiers de prévisions, instantanés ML et résultats
n'appartiennent pas au périmètre des checkpoints du worker.

## Validation et exploitation

```bash
python -m unittest discover -s tests -p 'test_*offline.py' -q
python -m pmu_geny.historiques_incrementaux --cache reference_pmu
```

La seconde commande produit uniquement l'inventaire local, sans réseau ni Sheets.
Pour publier, utiliser le workflow dédié ; les identifiants Google déjà configurés
dans les secrets Actions sont requis et ne sont jamais affichés.

Le test réel du 13 novembre a révélé un suffixe du lecteur vidéo
`00:00 | / | 00:00` après un classement `Dai`. Ce suffixe exact est ignoré pour
lire le rang et comparer les versions ; aucune valeur de classement n'est devinée.
Une seconde extraction réelle de Nimagine a validé 15 performances sur 15,
identité confirmée. Les diagnostics sont dans le rapport de validation et les
artefacts d'exécution, pas dans le code métier.

Les tests techniques ne démontrent pas un gain prédictif. Celui-ci doit être
mesuré séparément sur les pronostics pré-départ enregistrés.


### Partants sans historique : liens prioritaires et réserves

W02 rapproche les identités avant les relectures de carrières. Les lectures de
répertoire existantes servent les partants sans historique de J/J+1 en premier,
puis ceux de J+2/J+3. La cadence et les pauses restent communes. Tant qu’un
partant de J/J+1 n’a pas de source autorisée, la file ne relit pas une carrière
déjà exploitable pour un simple rafraîchissement. Les carrières absentes qui
ont un lien et les écarts confirmés avec une sortie PMU restent éligibles.

Pour un partant dont la carrière manque, la règle de réserve est la même que
dans W03 : seules les lignes vérifiées sont publiées, après deux captures
indépendantes concordantes pour un petit écart documenté. Aucun classement
n’est créé par défaut. Les écritures et leur vérification restent indépendantes.
