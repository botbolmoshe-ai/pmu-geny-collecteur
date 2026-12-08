# Sources du processus de production

État vérifié dans le code le 15 novembre 2026. La présence d'un collecteur
ne garantit ni la disponibilité de la source ni la complétude de chaque course.
Une absence reste signalée ; aucune valeur n'est fabriquée.

| Source | Données effectivement recherchées | Rôle et limites |
|---|---|---|
| **PMU**, flux public `online.turfinfo.api.pmu.fr` | Programme, date/RnCn/hippodrome, horaires et conditions de course ; partants et non-partants ; âge, sexe, gains, musique, driver/jockey, entraîneur, propriétaire et ferrure du jour ; cotes horodatées ; arrivées officielles ; commentaires et pronostics lorsqu'ils sont publiés. | Référence opérationnelle pour les courses, les partants et les résultats. Le flux public n'est pas une API contractuelle documentée. Les cotes restent informatives et hors des variables ML. |
| **Geny** | Programme et correspondance des courses PMU/Geny ; fiche et identifiant du cheval ; carrière détaillée : dates, hippodromes, discipline, distance, classement/disqualification, chrono et ferrure historique lorsqu'ils sont accessibles. | Source principale des historiques complets, via le collecteur individuel incrémental commun à la production et au rattrapage. Vérification du nombre de performances, de l'identité, des dates et des champs. Respect des refus 403/429 et des délais de reprise. |
| **Open-Meteo** | Prévisions horaires de température, humidité, vent et précipitations ; géocodage si la localisation est univoque. | Captures avant départ seulement, avec URL et horodatage. Une prévision n'est ni une mesure constatée ni l'état officiel de la piste. La précision piste/ville est conservée. |
| **Equidia — retirée du cycle actif** | Anciennes captures d'avis et de profils conservées pour traçabilité. | L'audit ci-dessous ne montre pas de commentaire détaillé supplémentaire par rapport à PMU. Aucun nouvel appel automatique ; aucun complément des critères courants ou des nouvelles variables ML. |
| **ZEturf — pilote désactivé par défaut** | Dernières minutes et bruits d’écurie des fiches de Vincennes, voir « Avis ZEturf en expérimentation ». | La collecte historique ramenait surtout des étiquettes génériques. Le pilote reste dépendant des droits de réutilisation et les nouveaux signaux attendent une évaluation. |
| **Zone-Turf — données héritées** | Anciennes lignes d'historique et anciens avis déjà enregistrés. | Le cycle actuel ne l'utilise plus comme collecteur principal. Ses identifiants restent distincts des identifiants Geny. Une correspondance vérifiée est nécessaire pour raccorder les anciennes lignes à une carrière Geny. |

**LeTROT** est une source officielle recommandée, mais aucun collecteur LeTROT
n'est actuellement branché dans la chaîne automatique. iTurf et Paris-Turf ne
sont pas des sources automatiques actives non plus. Les rapports d'écuries ne
disposent pas d'un collecteur dédié : seuls les éléments réellement publiés et
capturés ou des observations manuelles sourcées sont utilisables.

## Stockage et traçabilité

Google Sheets sert à consulter et publier les données. La branche GitHub
`pmu-data` conserve les captures validées, états de reprise, versions et preuves
de contrôle. Ces deux supports ne sont pas des fournisseurs de données
hippiques. Les historiques récupérés après une course ne réécrivent jamais les
pronostics ni les instantanés ML gelés avant son départ.

## Simplification fondée sur les données

Audit de 87 captures de courses V23 présentes dans `pmu-data` à la révision
`71fe2f5c`, le 15 novembre 2026 :

- Equidia : 1 168 avis non vides, dont 582 étiquettes génériques. Les 586
  commentaires détaillés restants sont tous identiques au commentaire PMU du
  même partant dans la même course : aucun commentaire détaillé supplémentaire.
- ZEturf : 1 035 avis non vides, dont 987 formules génériques relatives au nombre
  de « paramètres réunis ». Ce constat ne prouve aucun gain de pronostic.

PMU est désormais l'unique source des conditions et des critères courants du
cheval, y compris dans les nouvelles captures ML. Aucun ancien complément
Equidia/ZEturf/Zone-Turf n'est utilisé pour combler un champ PMU manquant.
Geny conserve son rôle pour les performances historiques. Open-Meteo est
conservé pour ses données météorologiques distinctes, sans prétendre que leur
présence améliore déjà le TOP3 : cet effet reste à mesurer hors échantillon.

Les anciennes colonnes d'avis, de pronostics et de sources Equidia/ZEturf sont supprimées
du registre et du schéma des publications. Les anciens indicateurs de couverture
de ces sources sont également retirés. La publication retire ces colonnes si
une ancienne exécution les réintroduit et relit les en-têtes après suppression.
Les archives et les pronostics gelés ne sont pas réécrits. Les parseurs des
anciens formats restent disponibles pour lire les archives, sans appel réseau
dans la production.

## Identifiants entre sources

`pmu_geny/identites_chevaux_verifiees.json` contient les correspondances
explicitement vérifiées. Pour Jiska de Dream : Zone-Turf **1717076**, Geny
**2724812**. Vérifications : nom et numéro 6 sur la course Geny 1698722
(16 novembre 2026, Nantes, R6C6), puis concordance de deux performances
anciennes (dates, hippodromes, discipline, distance, classement, chrono et
ferrure). La fiche Geny annonce 60 performances, toutes extraites lors de la
vérification locale du 15 novembre à 18:22 UTC.

Le contrôle exhaustif a également identifié 23 anciennes lignes portant le
numéro Zone-Turf avec une URL Geny déjà correcte. La réconciliation couvre
aussi ce format hybride. Le mode de maintenance `reconcilier_identites` du
workflow de rattrapage vérifie chaque doublon sur sa course, sa discipline,
sa distance et son classement, ainsi que la carrière Geny sauvegardée. Il
préserve les champs historiques complémentaires, sauvegarde les lignes
originales sur `pmu-data` avant toute suppression, puis applique un batch
atomique sous le verrou commun et contrôle les clés et les comptages après.

Le snapshot Sheets conserve désormais la provenance des identifiants. Le
rattrapage migre la cible sans changer le dénominateur de l'inventaire figé.
La publication réutilise les anciennes clés des performances concordantes et
ajoute seulement les lignes manquantes. Les numéros externes sans
correspondance vérifiée sont marqués `IDENTITE_A_VERIFIER` ; ils ne deviennent
jamais automatiquement des URL de cheval Geny. Le contrôle
`IDENTIFIANT_NON_CONCORDANT` reste actif.

## Avis ZEturf en expérimentation

Le raccordement lit des relevés JSON issus d'un flux ou d'un export dont la
réutilisation est autorisée. Le producteur des relevés doit séparer les
commentaires éditoriaux d'avant course et la rubrique « Bruits d’écurie ».
Dans « Dernières minutes », il doit retenir uniquement les avis éditoriaux
sur les partants. Écarter les avis génériques, les événements de course, les
arrivées et les commentaires d'après-course, même s'ils figurent sous la
rubrique d'un cheval. Un bruit d'écurie éditorial peut exprimer l'avis du
journaliste. Seule une attribution explicite signale une parole de l'entourage.

Le pilote du 9 décembre 2026 relève uniquement des compteurs de disponibilité
pour les courses sélectionnées aux jalons H-3 et H-2. Le journal du workflow
publie les nombres de partants avec commentaire et avec bruit d'écurie. Le
pilote ne conserve aucun texte, et peut être daté via `ZETURF_PILOTE_JOUR`.

La publication des textes est désactivée par défaut. Activer la variable
GitHub `ZETURF_COLLECTE_AUTORISEE=true` lorsque les droits couvrent la collecte,
le stockage sur `pmu-data`, la publication Sheets et l'expérimentation ML.
Le pilote couvre les courses PMU retenues à Vincennes au trot attelé. Il lit la
fiche publique sans compte, vérifie la date, l'hippodrome, le titre et les
identités, puis relève les avis nominatifs horodatés des « Dernières minutes »
et la rubrique « Bruits d’écurie ». Un départ ou une arrivée détecté invalide le
relevé. Une adresse non concordante est ignorée. Il espace les tentatives de
20 minutes par course et suspend la source pendant deux heures après un
refus HTTP 403 ou 429. Les échecs restent facultatifs pour la chaîne PMU.

Pour un flux ou un export autorisé, déposer un JSON par relevé
dans `<cache>/avis_zeturf_predepart/<AAAA-MM-JJ_RxCy>/<releve>.json`.
Utiliser un nom de relevé unique et conserver les précédents pour le rejeu.
La date et le numéro R/C dans l'URL doivent concorder avec la course PMU.
Valider également l'hippodrome et l'intitulé de la course chez le producteur
avant de déposer le fichier. Exemple de format avec données fictives.

```json
{
  "version": 1,
  "engagement": "2026-12-08_R1C1",
  "capture_utc": "2026-12-08T09:30:00Z",
  "url": "https://www.zeturf.fr/fr/course-du-jour/2026-12-08/R1C1-vincennes-exemple",
  "chevaux": {
    "1": {
      "nom": "Cheval Exemple",
      "commentaire": "Il retrouve son parcours favori.",
      "bruit_ecurie": "Il bénéficie d'un engagement favorable."
    }
  }
}
```

Utiliser l'heure réelle de capture, jamais l'heure de publication d'un
commentaire récupéré après coup. Le lecteur vérifie le numéro et le nom du
partant, ainsi que l'antériorité au départ et à l'instant de l'observation ML.
Les deux textes sont facultatifs. Omettre un type d'avis absent de la source.
Les colonnes d'observation apparaissent dans « Courses & Prévisions » à la
première publication d'un relevé valide. Les mentions de parcours, faute et
engagement alimentent les variantes de l'expérience ML. L'étude des interactions
métier peut aussi exploiter les intentions avec attribution explicite.
Les variables des modèles actifs et les prévisions déjà gelées restent inchangées.
