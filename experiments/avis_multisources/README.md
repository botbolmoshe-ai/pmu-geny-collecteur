# Expérimentation avis avant course — Geny / ZEturf

Branche isolée, sans fusion ni publication Sheets avant validation explicite. Aucun changement de W01/W02/W03, de la branche pmu-data ou des modèles actifs.

## Objectif
Vérifier la capacité réelle de collecter des commentaires individualisés avant course sur Geny et ZEturf, en complément du PMU. LeTROT constitue une alternative si ZEturf échoue. 24H au Trot reste un complément ponctuel.

## Protocole
1. Inspecter les pages publiques et les règles d'accès des deux sources; respecter les restrictions, arrêter sur 403/429, ne pas contourner. Réutiliser les captures et liens Geny existants si disponibles; ne pas lancer de collecte Geny concurrente avec W02/W03. Aucun scraping de masse.
2. Pilote prioritaire sur la prochaine réunion complète de trot à Vincennes dont les partants PMU sont connus, toutes courses du périmètre et tous partants, avant départ (pas uniquement le Quinté). Après analyse de ce premier pilote, étendre progressivement à d'autres hippodromes, sur au moins 3 journées au total (attelés/montés lorsque disponibles), puis mesurer séparément J/J+1 et H-3/H-2. Ne pas reconstituer artificiellement des observations passées.
3. Vérifier identité date/course/hippodrome/numéro/nom, non-partants exclus du dénominateur seulement si confirmés. Isoler ambiguïtés et commentaires non individuels.
4. Capturer localement/artefact privé seulement les informations nécessaires et autorisées; pas de texte tiers intégral dans le dépôt public. Stocker source, URL, heure de lecture UTC, heure de publication si attestée, départ, identifiants, nature (entourage/journaliste), statut et signaux structurés; distinguer indisponible, absent, invalide, non vérifié, refus HTTP. Ne jamais présenter l'heure de lecture comme celle de publication.
5. Signaux: forme, progression, rentrée, préparation, objectif, engagement, aptitude parcours/distance, ferrure, opposition, risque de faute, confiance et réserves. Ne pas inventer d'interprétation sans preuve. Détecter reprises et contradictions entre sources et PMU. Évaluer manuellement un échantillon de correspondances et de signaux.
6. Mesurer par source/course/jour: partants attendus, commentaires valides pré-départ, couverture = valides/attendus, couverture additionnelle vs PMU, signaux nouveaux, doublons, erreurs d'identité, latence, refus, volume de requêtes. Fournir détail des manquants et causes. Aucun signal post-départ dans les tests H-3/H-2.
7. Proposer un collecteur indépendant, lancement explicite uniquement, budget court et arrêt sûr; tests hors ligne sur fixtures synthétiques ou autorisées, logs synthétiques et résultats JSON/CSV locaux. Aucun secret Sheets, aucune écriture production, aucun lancement automatique, aucune promotion ML.

## Seuils de décision proposés (non acquis)
- Au moins 3 journées et 100 partants distincts par engagement, plusieurs réunions.
- Couverture individuelle >= 80% par source pour une intégration régulière; si inférieure, évaluer usage ponctuel et valeur marginale.
- >= 95% de correspondances et signaux corrects sur échantillon audité; zéro confusion d'identité non résolue parmi les lignes acceptées, zéro observation post-départ dans les données retenues.
- Mesurer la nouveauté réelle par rapport au PMU et les erreurs; aucune promesse de gain prédictif sans test temporel indépendant.
- GO uniquement après revue des preuves, conformité d'accès et coût opérationnel acceptable.

## Après GO (hors périmètre de cette branche)
Proposer schéma Google Sheets minimal (avis Geny/ZEturf, provenance, date, indicateurs structurés), reprise idempotente et intégration Direct/ML en shadow, ablation chronologique. Ne pas modifier les prédictions historiques figées. Validation explicite avant fusion et publication.

## Statut initial
Cadrage uniquement; collecteurs, accès réels, couverture, tests et valeur prédictive à démontrer.
