# Collecte et réparation des ferrures

## Causes constatées le 15 novembre 2026

Le collecteur de carrière Geny lisait le texte visible : les pictogrammes de
ferrure sont portés par des attributs `aria-label`, absents de ce texte. Les
14 898 performances du cache examiné n'avaient donc pas de champ `ferrure`.
Les colonnes de la Google Sheet étaient correctement associées.

Une autre erreur venait du scan de codes isolés dans le texte : PP pouvait
désigner la petite piste et Da être une partie du nom Da Costa. Ces éléments
ne deviennent plus des ferrures. Le moteur commun peut retirer ces anciennes
valeurs uniquement si le texte source est identique et démontre cette
confusion, sans supprimer une ferrure renseignée dans le nouveau cache.

Le flux PMU des partants de trot omet `deferre` lorsqu'aucun déferrage ou
plaquage n'est déclaré. Le collecteur conservait une cellule vide. Convention
recoupée sur les mêmes partants PMU du 13 novembre, R3C5, et Geny 1698194 :
Manzana Chenou et Makemyday sont explicitement FF chez Geny et sans `deferre`
chez PMU ; Midnight Oil et Manon de Busset sont FD / déferrés des postérieurs
dans les deux sources.

## Correction

- Pour chaque performance passée, lire les participations structurées Next.js
  et les libellés accessibles dans le DOM final après défilement. Vérifier
  l'identifiant, la date, le lieu, la discipline et la distance ; distinguer
  les courses multiples d'un même jour par classement et chrono. Une
  contradiction laisse la cellule non complétée et remonte un conflit.
- Traduire les codes **selon leur source**. Chez Geny : FF→F, DD→D4, DF→DA,
  FD→DP, PP→P4, PF→PA, FP→PP, PD→DP/PA et DP→DA/PP. Ne jamais interpréter
  directement un code Geny avec la table PMU.
- Pour un participant PMU complet et typé `allure=TROT`, avec identifiant et
  statut connu, l'absence de toute déclaration de ferrure devient F, avec
  provenance de cette convention. Un objet incomplet, du galop, une chaîne
  vide ou un code inconnu ne déclenchent pas ce remplacement.
- Conserver source, URL, valeur brute et date de capture. Ne pas emprunter
  la ferrure de la course actuelle pour remplir une performance ancienne.

## Reprise et suivi

Le cycle principal répare d'abord les historiques depuis les HTML déjà
sauvegardés : aucune requête Geny supplémentaire. Les versions précédentes
sont archivées, les CSV régénérés et la date originale de capture conservée.
Les partants PMU incomplets sont relus depuis leur course d'origine ; seuls
les champs ferrure manquants d'une identité concordante sont enrichis. Une
erreur 403/429 interrompt cette reprise, sans contournement. Les fichiers
encore incomplets ne sont pas relus avant six heures.

Les deux reprises passent par le moteur Sheets commun et ses contrôles
antidoublons. Les cellules existantes sont mises à jour sans nouvelle ligne
pour la même performance. Les pronostics figés et instantanés d'entraînement
ne sont pas réécrits par la réparation.

Chaque historique expose `ferrures_renseignees`, `ferrures_manquantes` et
`ferrures_statut`. Une carrière complète avec des ferrures manquantes reste
à enrichir dans les collecteurs existants ; le rattrapage ne peut plus se
déclarer terminé dans ce cas. Le bilan expose
`historiques_ferrures_a_completer`. Les pauses de source sont conservées.

## Vérification initiale sur une copie réelle

48 archives exploitables : 42 historiques enrichis, 1 091 ferrures récupérées,
aucun conflit. Deuxième passage : zéro ajout. Relecture officielle de
95 courses PMU : 433 ferrures supplémentaires, aucune erreur HTTP. Ces
chiffres décrivent la validation locale ; les journaux du cycle de production
font foi pour la publication réelle.

Tests : tables propres aux sources, identité et courses multiples, absence
de fausse imputation, conservation d'une ferrure connue, régression bloquée,
reprise reproductible, respect du 429, mise à jour d'une cellule existante
sans doublon et compilation du Python intégré aux workflows.

## Audit W03 du 3 décembre 2026 (#180)

Le checkpoint [`f02423dc`](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/commit/f02423dc650898096f00651387464094586516a4) reproduit les 428 cibles W03, les 443 carrières distinctes à reprendre et les 1 976 cibles publiées sur 2 584. Les 428 cibles correspondent à 420 identifiants Geny. Les JSON de carrière contiennent 10 865 lignes manquantes chez 401 de ces chevaux. Le compteur de file additionne 11 426 lignes avec les contextes répétés et son état précédent.

| Cause observée dans le corpus | Lignes |
| --- | ---: |
| Archive HTML absente du corpus restauré | 10 736 |
| Ligne non rapprochée dans les archives présentes | 129 |
| Preuve de ferrure à contrôler | 0 |
| Code non reconnu, jointure ambiguë, conflit ou troncature démontrée | 0 |

Le profil compte 9 428 performances attelées et 1 437 montées. La source des 10 865 lignes est Geny. Le pays reste indéterminé faute de preuve à la clé de la performance. Les millésimes 2019 à 2026 comptent respectivement 12, 96, 311, 669, 1 158, 1 764, 2 937 et 3 918 lignes. Le rapport JSON détaille chaque date, clé de rapprochement, discipline, source et cause observée. La valeur « archive absente du corpus » laisse ouverte l'existence d'archives Actions supplémentaires.

```sh
python -m scripts.auditer_ferrures_w03 --cache /chemin/vers/copie-pmu-data --sortie /tmp/profil-w03.json
python -m pmu_geny.reparer_ferrures --cache /chemin/vers/copie-pmu-data --remettre-en-file
```

La réparation a lu les 53 HTML durables, dont 35 correspondent aux 420 identifiants. Les 39 HTML supplémentaires de l'artefact du run cité ne sont associés à aucun de ces identifiants. Le rejeu des 92 HTML a donné zéro ferrure, zéro conflit, zéro dossier réinscrit et zéro requête Geny. Les 10 865 lignes manquantes sont restées identiques. La comparaison de 220 versions historiques des chevaux ciblés n'a trouvé aucune ferrure exploitable pour les lignes manquantes sur date, lieu, discipline, distance, classement et chrono. Aucune publication de ferrure n'a donc pu être relue. Les archives Actions en dehors de ce corpus restent à inventorier.

### Qualification des passages W03

- Le [run 46982186450](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46982186450) a été demandé à 23 h 10 et a démarré son travail vers 23 h 25, heure de Paris. Son bilan associe `MAX_CHEVAUX_ATTEINT` à `HISTORIQUE_PARTANT_MANQUANT`. Après la reprise prioritaire, le sous-passage a confirmé 18 chevaux dans Sheets, avec zéro ajout de performance et zéro requête Geny. Le libellé désignait l'appel interne `max_chevaux=0`. Le journal distingue désormais `SYNCHRONISATION_SEULE` du motif de report de l'acquisition.
- Les runs [46987310027](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46987310027), [46992113505](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46992113505) et [46996728953](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/46996728953) ont servi les partants prioritaires et différé le fond. Le [run 47001036752](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/47001036752) a posé un cooldown. Les runs [47005205927](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/47005205927) et [47009317214](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/actions/runs/47009317214) ont différé le fond pour `COOLDOWN_GENY_GLOBAL`. Les métadonnées indiquent `workflow_dispatch` et les journaux montrent `manuel=False` avec `--dedie --nocturne`. Le créneau autour de 23 h 55 à 03 h 12 comporte des déclenchements du minuteur externe.
- À l'heure de sauvegarde de la file W03, le sélecteur propose 429 acquisitions de carrières avant les 420 enrichissements sur l'état enregistré, après déduplication du travail par identité. Après reconstruction de la file sur le cache restauré, 409 cibles restent en manque de ferrure et le sélecteur place 464 acquisitions avant les 401 enrichissements distincts. Ces comptages s'arrêtent au sélecteur. Le checkpoint W02 donne 109/110 historiques complets pour J et 50/184 pour J+1.
- Les deux heures s'appliquent déjà dans `accepter` après une capture validée qui laisse des ferrures à compléter. Le délai de six heures qui accompagne `PUBLICATION_GENY_EN_ATTENTE`, les six heures après exception générale et les 168 heures de `RECHERCHE_GENY_NON_AUTORISEE` relèvent d'autres conditions. Les pauses partagées 403/429 ont leurs propres échéances.

Le test hors ligne relie le profil d'une preuve, la réparation, la version historique, la file de publication et la mise à jour relue sur la clé existante. Le second passage ne réécrit aucune cellule. La preuve attendue pour fusion concerne des corrections sur des lignes réelles. Elle nécessite des archives complémentaires ou un pilote isolé avec une capture admissible et une cible Sheets isolée. L'activation d'une réserve de budget W03 reste conditionnée à ce pilote. La [PR #92](https://github.com/botbolmoshe-ai/pmu-geny-collecteur/pull/92) avait déjà constaté une absence de réparation locale sur le checkpoint du 20 novembre et attendait elle aussi une publication réelle.
