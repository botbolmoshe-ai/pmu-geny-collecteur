"""Profils du référentiel, sourcés hors réseau et sans modifier le score Direct/ML."""
from collections import defaultdict
from datetime import date, timedelta
import re

from .echeances_production import PARIS, instant, lire
from .formes_contextuelles_v32 import _classement, _discipline
from .identites_chevaux import source_identifiant
from .selection_metier_v20_4 import normaliser, normaliser_hippodrome
from .sorties_pmu import SORTIES, resultat
from .liaison_chevaux_v22 import nom_normalise

# Bornes publiées par LeTrot pour les saisons documentées dans ce registre.
SAISONS = (
    ('2025-10-30', '2026-02-28',
     'https://statics.letrot.com/wletrotcom/uploads/media/16102025-cp-lancement-meeting-d-hiver-68f118a9a897e030704820.pdf'),
    ('2026-10-29', '2027-03-06',
     'https://statics.letrot.com/wletrotcom/uploads/media/dp-meeting-hiver-vdef-6af593b5dbbf3569383322.pdf'),
)
QUALIFICATIONS = {
    'prix de bretagne', 'prix du bourbonnais', 'criterium continental', 'prix tenor de baune',
    'prix de bourgogne', 'prix de belgique', 'prix jag de bellouet', 'prix bilibili', 'prix du calvados',
}
FINALES = {'prix d amerique', 'prix de france', 'prix de paris', 'prix de cornulier', 'prix de l ile de france'}
# Titres ouverts de référence dont la discipline doit être cohérente.
MAJEURES_ATTELE = {'prix d amerique', 'prix de france', 'prix de paris'}
MAJEURES_MONTE = {'prix de cornulier', 'prix de l ile de france'}
IDENTITES = {'ID_PMU_VERIFIE', 'NOM_EXACT_ET_ID_GENY_CONFIRME'}
MIN_SORTIES = 10

# Quelques preuves officielles antérieures nécessaires pour ne pas déclasser
# un champion dont le palmarès est plus ancien que les saisons indexées.
BILAN_2023 = 'https://statics.letrot.com/wletrotcom/uploads/media/bilan-d-activite-2023-65d4a4acaeb6f797345652.pdf#page=32'
BILAN_2024 = 'https://doc.letrot.com/site/DOCLETROT/BILAN2024.pdf#page=32'
PREUVES_ANTERIEURES = {
    '2609226': ('2023-01-29', 'Prix d’Amérique', BILAN_2023),
    '2744326': ('2023-02-19', 'Prix Comte Pierre de Montesson', BILAN_2023),
    '2740113': ('2024-01-27', 'Prix Ourasi', BILAN_2024),
    '2710895': ('2024-01-27', 'Prix Bold Eagle', BILAN_2024),
}


def categorie_course(titre):
    titre = re.sub(r' (?:amerique|cornulier) races (?:q(?:ualif)? ?[1-6]|finale)$', '', normaliser(titre))
    titre = re.sub(r' (?:legend|speed|marathon) race$', '', titre)
    titre = re.sub(r' (?:amerique|cornulier) races (?:pmu|zeturf)$', '', titre)
    return titre


def rang_signale(valeur):
    brut = str(valeur or '').strip().casefold()
    rang = re.fullmatch(r'(\d{1,2})(?:er|e|eme|ème)?', brut)
    if rang:
        return int(rang[1])
    if not brut or normaliser(brut) in {'np', 'n p', 'non partant', 'non partante', 'forfait'}:
        return None
    return 0 if _classement(brut) is not None else None


def preuves_pmu(cache, observation, *, index=None):
    """Participations effectives : mêmes course, identités et résultat PMU."""
    from .historiques_incrementaux import course_geny_connue
    from .sync_google_sheets import champs_course_pmu, course_info

    preuves = defaultdict(list)
    for path in sorted((cache / SORTIES).glob('????-??-??_R*C*.json')):
        jour, _, code = path.stem.partition('_')
        doc = lire(path)
        depart = instant(doc.get('depart'))
        if (doc.get('course') != path.stem or doc.get('date') != jour
                or not normaliser_hippodrome(doc.get('hippodrome'))
                or not depart or depart >= observation):
            continue
        source = doc.get('source') or ''
        rn, _, cn = code.partition('C')
        date_pmu = jour[8:] + jour[5:7] + jour[:4]
        if not re.fullmatch(r'https://online[.]turfinfo[.]api[.]pmu[.]fr/rest/client/\d+/programme/'
                            rf'{date_pmu}/{rn}/C{cn}/participants', source):
            continue
        info = course_info(cache, code, jour)
        titre = info.get('nom') or ''
        cle = categorie_course(titre)
        groupe = normaliser(champs_course_pmu(info)['course_categorie_pmu']) == 'groupe i'
        # Un homonyme hors Vincennes ne constitue pas une grande finale.
        if cle in FINALES and normaliser_hippodrome(doc.get('hippodrome')) != 'vincennes':
            titre += ' · ' + str(doc.get('hippodrome'))
        hiver = (normaliser_hippodrome(doc.get('hippodrome')) == 'vincennes'
                 and any(debut <= jour <= fin for debut, fin, _ in SAISONS))
        if (not (groupe or hiver and cle in QUALIFICATIONS | FINALES) or instant(info.get('depart')) != depart
                or normaliser_hippodrome(info.get('hippodrome')) != normaliser_hippodrome(doc.get('hippodrome'))
                or info.get('discipline') != doc.get('discipline')):
            continue
        arrivee = lire(cache / 'arrivees' / path.name)
        stamp = instant(arrivee.get('verifie_utc'))
        if (arrivee.get('source') != 'PMU_API_PARTICIPANTS' or arrivee.get('date') != jour
                or arrivee.get('course') != code or not stamp or not depart < stamp <= observation):
            continue
        podium = arrivee.get('podium_definitif_pmu')
        if (not isinstance(podium, list) or len(podium) != 3 or len(set(podium)) != 3
                or any(type(n) is not int for n in podium)):
            continue
        cid = course_geny_connue(cache, path.stem) if index is not None else None
        for s in doc.get('sorties', ()):
            if (not s.get('id_pmu') or not nom_normalise(s.get('nom')) or type(s.get('numero')) is not int
                    or not (preuve := instant(s.get('verifie_utc'))) or not depart < preuve <= observation):
                continue
            cles = [('PMU', str(s['id_pmu']), nom_normalise(s['nom']))]
            ident = str(s.get('id_geny') or '')
            if ident and s.get('methode_identite') in IDENTITES:
                cles.append(('GENY', ident))
            elif ident and index is not None:
                lien, methode = index.resoudre(s['nom'], cid, s['numero'], id_pmu=s['id_pmu'])
                if methode in IDENTITES and str(lien.get('id')) == ident:
                    cles.append(('GENY', ident))
            rang = rang_signale(resultat(s))
            if rang is None or (s['numero'] in podium and rang != podium.index(s['numero']) + 1):
                continue
            if 1 <= rang <= 3:
                if podium[rang - 1] != s['numero']:
                    continue
                if groupe or hiver and cle in FINALES:
                    for key in cles:
                        preuves[key].append((2, jour, titre, doc['discipline'], rang, source))
                    continue
            if hiver and cle in QUALIFICATIONS | FINALES:
                for key in cles:
                    preuves[key].append((1, jour, titre, doc['discipline'], rang, source))
    return preuves


def preuves_geny(ident, historique, date_observation):
    """Accepter un podium de Groupe I si la catégorie est explicitement sourcée."""
    preuves = []
    for row in historique:
        jour = row.get('date_course_historique') or row.get('date') or ''
        rang = rang_signale(row.get('classement'))
        url = row.get('url_source_geny')
        try:
            date.fromisoformat(jour)
        except (TypeError, ValueError):
            continue
        if (jour >= date_observation or rang not in (1, 2, 3)
                or not normaliser_hippodrome(row.get('hippodrome')) or _discipline(row.get('discipline')) not in {'a', 'm'}
                or source_identifiant(ident, url) != 'geny' or row.get('cle_sortie_pmu')):
            continue
        cat = normaliser(row.get('groupe_geny') or row.get('categorie_geny'))
        if cat not in {'1', 'i', 'groupe 1', 'groupe i'}:
            continue
        texte = [element.strip() for element in str(row.get('texte_source') or '').split('|')]
        titre = (texte[4] if len(texte) >= 5 and texte[0] == jour
                 and normaliser(texte[4]).startswith(('prix ', 'criterium ')) else 'Groupe I')
        if categorie_course(titre) in FINALES and normaliser_hippodrome(row.get('hippodrome')) != 'vincennes':
            titre += ' · ' + str(row.get('hippodrome'))
        preuves.append((2, jour, titre, row.get('discipline', ''), rang, url))
    return preuves


def compte_sorties(historique, date_observation, *, depuis=None, discipline_cible=None, observation=None):
    """Compter par course documentée, sans faire d'un résultat inconnu un succès."""
    sorties = defaultdict(set)
    for row in historique:
        jour = row.get('date_course_historique') or row.get('date') or ''
        hip = normaliser_hippodrome(row.get('hippodrome'))
        discipline = _discipline(row.get('discipline')) or normaliser(row.get('discipline'))
        brut = row.get('classement')
        officiel_du_jour = (observation and jour == date_observation and row.get('cle_sortie_pmu')
                            and (stamp := instant(row.get('sortie_pmu_verifiee_utc'))) and stamp <= observation)
        if (not jour or jour > date_observation or (jour == date_observation and not officiel_du_jour) or not hip
                or normaliser(brut) in {'np', 'n p', 'non partant', 'non partante', 'forfait'}
                or depuis and jour < depuis or discipline_cible and discipline != discipline_cible):
            continue
        cle = jour, hip, discipline, ''.join(str(row.get('distance_m') or '').split())
        rang = rang_signale(brut)
        if rang is not None:
            sorties[cle].add(rang)
        else:
            sorties[cle]
    resultats = [next(iter(v)) for v in sorties.values() if len(v) == 1]
    return (len(sorties), sum(v == 1 for v in resultats), sum(1 <= v <= 3 for v in resultats), len(resultats))


def palmares_champion(elite):
    """Des victoires distinctes, dans une même discipline et non un simple taux.
    Deux grandes finales sur des saisons différentes, trois grandes finales,
    ou trois Groupes I sur deux saisons dont au moins une grande finale.
    Une ligne répétée PMU/Geny n'est jamais une nouvelle victoire.
    """
    dates = defaultdict(list)
    for preuve in elite:
        niveau, jour, titre, discipline, rang, url = preuve
        d = _discipline(discipline)
        if niveau == 2 and d in {'a', 'm'}:
            dates[(d, jour)].append(preuve)
    for d in ('a', 'm'):
        victoires = []
        majeures = []
        titres = MAJEURES_ATTELE if d == 'a' else MAJEURES_MONTE
        for (disc, jour), preuves in sorted(dates.items()):
            if disc != d or {p[4] for p in preuves} != {1}:
                continue
            majeur = next((p for p in preuves if categorie_course(p[2]) in titres), None)
            preuve = majeur or preuves[0]
            victoires.append(preuve)
            if majeur:
                majeures.append(majeur)
        # Saison de trot : novembre à octobre, afin de ne pas confondre
        # deux courses du même meeting d'hiver de part et d'autre du 1er janvier.
        def saisons(ps):
            return {date.fromisoformat(p[1]).year - (date.fromisoformat(p[1]).month < 11) for p in ps}
        if (len(majeures) >= 3 or len(majeures) >= 2 and len(saisons(majeures)) >= 2
                or len(victoires) >= 3 and majeures and len(saisons(victoires)) >= 2):
            return d, victoires, majeures
    return None


def classer(ident, historique, preuves, observation, *, crack_series=None):
    date_obs = observation.astimezone(PARIS).date()
    jour = date_obs.isoformat()
    recent = (date_obs - timedelta(days=365)).isoformat()
    n, v, p, connus = compte_sorties(historique, jour, observation=observation)
    regulieres = [(libelle, compte_sorties(historique, jour, depuis=recent, discipline_cible=d, observation=observation))
                  for d, libelle in (('a', 'Attelé'), ('m', 'Monté'))]
    from .profils_partants import VICTOIRES_GROUPE_I_ATTESTEES

    preuves_anciennes = [
        (2, date, titre, 'Attelé', 1, source)
        for date, titre, source in VICTOIRES_GROUPE_I_ATTESTEES.get(ident, ())
        if date < jour
    ]
    if (historique_preuve := PREUVES_ANTERIEURES.get(ident)) and historique_preuve[0] < jour:
        date, titre, source = historique_preuve
        preuves_anciennes.append((2, date, titre, 'Attelé', 1, source))
    elite = sorted(set([*preuves, *preuves_geny(ident, historique, jour), *preuves_anciennes]),
                   key=lambda row: (row[0], row[1], row[2], row[3], row[4], row[5]), reverse=True)
    profil, indices = '', []
    if elite:
        niveau, date, titre, discipline, rang, url = elite[0]
        discipline = {'TROT_ATTELE': 'Attelé', 'TROT_MONTE': 'Monté'}.get(discipline, discipline)
        profil = 'Crack confirmé' if niveau == 2 else 'Candidat Crack'
        if champion := palmares_champion(elite):
            d, victoires, majeures = champion
            profil = 'Grand Champion'
            indices.append(f'Grand Champion · {len(victoires)} victoires Groupe I distinctes, '
                           f'dont {len(majeures)} grande(s) finale(s) · '
                           f'{"Attelé" if d == "a" else "Monté"}')
            for _, date_v, titre_v, _, _, url_v in victoires:
                indices.append(f'Victoire · {titre_v} · {date_v} · {url_v}')
        indices.append(f'{profil} · {titre} · {discipline} · {date}' + (f' · rang {rang}' if rang else ''))
        indices.append(f'Preuve : {url}')
    if crack_series:
        from .crack_series import indice
        indices.append(indice(crack_series))
        if crack_series['rang'] <= 10 and not profil:
            profil = 'Candidat Crack'
            indices.append('Top 10 annuel : potentiel élite à confirmer par le palmarès Groupe I')
    for libelle, (m, w, q, _) in regulieres:
        if m >= MIN_SORTIES and (w >= 3 or q * 2 >= m):
            profil = profil or 'Performeur Régulier'
            indices.append(f'Performeur Régulier · {w} victoire(s), {q} podium(s) / {m} sorties {libelle.lower()} sur 12 mois')
        elif m or libelle == 'Attelé':
            indices.append(f'{libelle} · {w} victoire(s), {q} podium(s) / {m} sorties sur 12 mois')
    if n and p * 100 > 65 * n:
        if n >= MIN_SORTIES:
            indices.append(f'Palmarès carrière · {p}/{n} podiums ({100*p/n:.1f} %) · {v} victoire(s)')
        else:
            indices.append(f'Taux >65 % à confirmer · {p}/{n} podiums · moins de {MIN_SORTIES} sorties')
    if connus < n:
        indices.append(f'{n - connus} résultat(s) inconnu(s) ou contradictoire(s) · taux minimum')
    if not profil:
        profil = 'Évalué · aucun profil confirmé' if n >= MIN_SORTIES else 'Données insuffisantes'
    return profil, '\n'.join(indices)
