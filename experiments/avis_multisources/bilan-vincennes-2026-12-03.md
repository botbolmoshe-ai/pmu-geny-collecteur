# Pilote Vincennes R1 du 3 décembre 2026

**NO GO pour l’intégration régulière.** ZEturf apporte des avis sur neuf
partants supplémentaires dans l’instantané PMU comparé, avec une couverture
individuelle de 44,5 %. Geny reste sans mesure directe. Une nouvelle
observation Geny peut être menée sur un créneau réservé et le complément
ponctuel ZEturf mérite une vérification sur plusieurs journées.

## Observations

Le 2 décembre à 23 h 21, heure de Paris, le passage final a lu les huit
pages publiques ZEturf avant les départs du lendemain (13 h 55 à 18 h).
Le serveur a répondu 200 sur les huit courses et pour `robots.txt`.
Le collecteur réutilise la révision PMU/Geny
`63e5494871ade5ef1afb1d1f40de1f0b2c6f5458`. Le programme déclare
111 chevaux. Le cache PMU confirme un non-partant en C2 et fixe le
dénominateur à 110. Les dates de publication des textes ZEturf
n’étaient pas attestées. Le journal conserve les heures de lecture.
[ZEturf R1 Vincennes](https://www.zeturf.fr/fr/reunion-du-jour/2026-12-03/R1-vincennes),
[robots.txt ZEturf](https://www.zeturf.fr/robots.txt).

### ZEturf par course

« Reçus » compte les entrées, y compris les libellés de confiance standardisés
liés à une ligne. « Valides » compte les fragments éditoriaux acceptés par
l’heuristique. « En plus » compte les partants couverts par ZEturf dépourvus
d’avis éditorial dans le cache PMU. « Candidats » compte les catégories
lexicales à vérifier. « Répétés » compte les occurrences d’un même texte
au sein d’une course, première occurrence comprise.

| Course | Attendus | Reçus | Valides | Couverture | Avis PMU | En plus | Candidats | Répétés | Conflits | Req. | Durée (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| C1 | 18 | 24 | 6 | 33,3 % | 18 | 0 | 3 | 17 | 0 | 1 | 2,891 |
| C2 | 11 | 17 | 6 | 54,5 % | 6 | 2 | 1 | 11 | 0 | 1 | 1,396 |
| C3 | 10 | 15 | 5 | 50,0 % | 6 | 1 | 1 | 9 | 0 | 1 | 0,939 |
| C4 | 12 | 17 | 5 | 41,7 % | 6 | 1 | 0 | 11 | 0 | 1 | 1,088 |
| C5 | 13 | 20 | 7 | 53,8 % | 6 | 2 | 3 | 13 | 0 | 1 | 1,061 |
| C6 | 17 | 23 | 7 | 41,2 % | 7 | 1 | 0 | 16 | 1 | 1 | 0,964 |
| C7 | 18 | 25 | 7 | 38,9 % | 8 | 1 | 2 | 18 | 0 | 1 | 0,993 |
| C8 | 11 | 17 | 6 | 54,5 % | 6 | 1 | 0 | 11 | 0 | 1 | 0,610 |
| **R1, robots inclus** | **110** | **158** | **49** | **44,5 %** | **63** | **9** | **10** | **106** | **1** | **9** | **10,003** |

La couverture éditoriale passe de 63/110 (57,3 %) avec PMU à 72/110
(65,5 %) avec l’union des sources, soit +8,2 points. Sur les 61 partants
sans fragment ZEturf accepté, 60 ont des libellés standardisés seuls et un
rapprochement est mis de côté en C6 en raison d’une différence de nom avec
suffixe pays. Aucun doublon exact avec les textes PMU et aucune divergence
explicite de ferrure n’ont été détectés par les règles. Les paraphrases
restent possibles.

### Geny par course

Les huit correspondances de course sont retrouvées dans le programme
Geny en cache. Quatre courses (C1 à C4) disposent aussi de preuves de
liens individuels issues de captures de production HTTP 200 antérieures.
Ces preuves valident l’existence de liens vers les partants et ne
documentent pas le contenu éditorial. Le contrôle GitHub a constaté
W03 en cours. Aucune requête directe vers Geny n’a été envoyée et ses
règles d’accès courantes, les commentaires et la latence demeurent à vérifier.

| Course | Attendus | Reçus | Valides | Couverture et apport | Req. source |
|---|---:|---:|---:|---|---:|
| C1 | 18 | 0 | 0 | Non mesurés | 0 |
| C2 | 11 | 0 | 0 | Non mesurés | 0 |
| C3 | 10 | 0 | 0 | Non mesurés | 0 |
| C4 | 12 | 0 | 0 | Non mesurés | 0 |
| C5 | 13 | 0 | 0 | Non mesurés | 0 |
| C6 | 17 | 0 | 0 | Non mesurés | 0 |
| C7 | 18 | 0 | 0 | Non mesurés | 0 |
| C8 | 11 | 0 | 0 | Non mesurés | 0 |

Aucun décompte d’erreurs d’identité, de doublons ou de signaux n’est
interprétable pour Geny. Le passage final a passé environ 0,01 s dans
les vérifications locales de correspondance Geny. La garde de concurrence
a également été exercée séparément via GitHub.

## Audit manuel et coût

- **C1.** Les six fragments acceptés concordent avec les numéros et noms
  dans le tableau et avec les mentions nominatives dans le texte signé.
  La méthode perd au moins deux avis sur les chevaux de tête lorsque
  le journaliste les désigne ensuite indirectement. Trois fragments
  acceptés illustrent aussi des signaux manqués par le lexique, notamment
  l’aptitude démontrée par une victoire sur le profil et la contrainte
  d’une position extérieure derrière l’autostart.
- **Apport C1.** Parmi les trois catégories candidates, aptitude et
  régularité d’Intrépide des Bois étaient déjà documentées par PMU sous
  une autre formulation. Pour Laredo Boko, les deux sources reprennent
  la même troisième place et ZEturf ajoute une réserve éditoriale
  de confirmation. C’est une nuance de jugement, avec zéro fait nouveau
  confirmé sur les trois candidats audités. Les sept autres candidats de
  la réunion restent à auditer.
- **Coût.** Le passage final a pris 10,003 s, dont 8,395 s mesurées
  dans les neuf requêtes ZEturf. Le diagnostic direct, le passage
  C1 et la première répétition C1–C8 ont ajouté 14 requêtes ZEturf,
  soit 23 requêtes directes pour l’ensemble du travail, dont une 404
  sur une route programme abandonnée. Une requête PMU a confirmé
  le programme. Les participants, les avis PMU et les correspondances
  Geny ont ensuite été relus depuis Git. Le collecteur n’appelle aucun
  modèle ni service d’extraction payant.
- **Périmètre statistique.** Une seule réunion, mesurée à J+1. Aucun relevé
  J, H−3 ou H−2, ni résultat prédictif. Le seuil de 80 % de couverture
  régulière n’est atteint sur aucune course ZEturf. Le seuil de qualité
  sur plusieurs journées reste à évaluer, surtout pour les avis
  indirects, les contradictions et le contenu réel de Geny.
