"""Lecture bornée des données publiques Geny. Aucune navigation supplémentaire en cas de refus."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
from email.parser import BytesParser
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .avis_geny import requetes
from .cadence_geny import reprise_serveur
from .controle_historique import DISQUALIFICATIONS_GENY, classifier
from .echeances_production import AVIS_GENY_ETAT, PARIS, instant, lire, sauver
from .ferrures_geny import CODES
from .departs_trot import depart_historique_geny
from .liaison_chevaux_v22 import nom_normalise
from .repertoires_geny import cle_course, hippodrome_geny, liens_repertoire

DOSSIER = 'sources_geny/repertoires'
FRAICHEUR_LIENS = timedelta(hours=12)
UTC = timezone.utc


def charger(chemin):
    """Client de l'essai R1C1. Une seule requête, sans relance ni redirection."""
    from .collecte_geny_v4 import diagnostic_acces
    meta = {'requetes': 1, 'par_ressource': {'document': 1}}
    try:
        with TemporaryDirectory() as dossier:
            page = Path(dossier) / 'page'
            proc = subprocess.run([
                'curl', '-q', '--silent', '--show-error', '--globoff', '--max-time', '25',
                '--max-filesize', '8000000', '--dump-header', '-', '--output', str(page),
                '--write-out', '%{http_code}', 'https://www.geny.com/' + chemin,
            ], capture_output=True, timeout=30)
            code = int(proc.stdout[-3:] or b'0')
            meta['http'] = code
            headers = proc.stdout[:-3].strip().split(b'\r\n\r\n')[-1]
            retry = reprise_serveur(BytesParser().parsebytes(headers.partition(b'\n')[2]).get('Retry-After'),
                                   datetime.now(UTC))
            if retry:
                meta['reprise_au_plus_tot_utc'] = retry.isoformat()
            if proc.returncode and code not in (403, 429):
                return '', dict(meta, statut='PAGE_TROP_GRANDE' if proc.returncode == 63 else 'ERREUR_RESEAU',
                                curl=proc.returncode)
            brut = page.read_bytes()[:8_000_001] if page.exists() else b''
            meta['octets'] = len(brut)
    except (OSError, ValueError, subprocess.TimeoutExpired) as erreur:
        return '', dict(meta, statut='ERREUR_RESEAU', cause_transport=type(erreur).__name__)
    html = brut.decode('utf-8', 'replace')
    titre = re.search('<title[^>]*>(.*?)</title>', html, re.I | re.S)
    texte = re.sub('<[^>]+>', ' ', html[:5000])
    verdict = diagnostic_acces(code, titre[1] if titre else '', texte, html)
    if verdict in ('ACCES_LIMITE_429', 'ACCES_REFUSE_403'):
        # Distinguer une réponse HTTP de la détection dans le document 200.
        # Ne journaliser que des catégories : aucune page ni texte personnel.
        if code in (403, 429):
            meta['preuve_refus'] = 'CODE_HTTP'
        elif re.search(r"error_status\s*:\s*['\"]" + verdict[-3:] + r"['\"]", html):
            meta['preuve_refus'] = 'MARQUEUR_ERROR_STATUS'
        elif titre and re.search(r"trop de requ[eê]tes|acc[eè]s refus[eé]", titre[1], re.I):
            meta['preuve_refus'] = 'TITRE_ERREUR'
        else:
            meta['preuve_refus'] = 'TEXTE_ERREUR'
        # TRACE_DIAGNOSTIC_GENY : les marqueurs peuvent coexister avec du contenu métier. Les tracer
        # séparément, sans restituer le document ni modifier le verdict.
        titre_normalise = (titre[1] if titre else '').casefold()
        texte_normalise = texte.casefold()
        meta['indices_refus'] = {
            'titre_limitation': bool(re.search(r'trop de requ[eê]tes', titre_normalise)),
            'texte_limitation': bool(re.search(r'\b429\b', texte_normalise[:1500])
                and re.search(r'trop de requ[eê]tes', texte_normalise[:1500])),
            'titre_refus': bool(re.search(r'acc[eè]s refus[eé]', titre_normalise)),
            'texte_refus': bool(re.search(r'(?m)^\s*403\s*$', texte[:1200])
                and re.search(r'acc[eè]s refus[eé]', texte[:1200], re.I)),
            'marqueur_429': bool(re.search(r"error_status\s*:\s*['\"]429['\"]", html)),
            'marqueur_403': bool(re.search(r"error_status\s*:\s*['\"]403['\"]", html)),
            'indice_fiche': 'ficheCheval' in html,
            'indice_crible': 'crible_long' in html or 'crible_court' in html,
            'sha256_document': sha256(brut).hexdigest(),
        }
        if code in (403, 429):
            meta['reponses_refusees'] = {str(code): 1}
        return '', dict(meta, refus=verdict[-3:], statut=verdict)
    if code != 200:
        return '', dict(meta, statut=f'HTTP_{code}')
    if not brut or len(brut) > 8_000_000:
        return '', dict(meta, statut='PAGE_TROP_GRANDE' if brut else 'PAGE_VIDE')
    return html, dict(meta, statut='OK')


def repertoire(html, jour):
    liens = {}
    for _, liste in requetes(html, 'chevaux-du-jour', jour, type_donnees=list):
        for ligne in liste:
            cheval = ligne['cheval']
            ident, slug = str(cheval['id']), cheval.get('slug') or ''
            if cheval.get('discipline') != 'TROT' or not re.fullmatch(r'\d{4,15}', ident):
                continue
            if not re.fullmatch('[a-z0-9-]+', slug):
                continue
            for p in ligne['participations']:
                if (p['dateReunion'] != jour or p['etatParticipation'] != 'PARTANT'
                        or str(p['idCheval']) != ident or nom_normalise(p['nomCheval']) != nom_normalise(cheval['nom'])):
                    continue
                cle = cle_course(p['nomReunion'], p['numeroCourse'], p['heureCourse'])
                numero = str(p['numeroCheval'])
                fiche = dict(id=ident, nom=cheval['nom'], preuve='REPERTOIRE_GENY',
                             url_geny=f'https://www.geny.com/cheval/{ident}-{slug}', course=str(p['idCourse']))
                partants = liens.setdefault(cle, {})
                if partants.setdefault(numero, fiche) != fiche:
                    partants[numero] = None
    return liens


def liens_course(cache, engagement, course, now, *, repertoire_avis=False):
    depart = instant(course.get('depart'))
    if not depart or depart <= now:
        return {}
    local = depart.astimezone(PARIS)
    jour, code = engagement.split('_')
    if jour != local.date().isoformat():
        return {}
    doc = lire(cache / DOSSIER / f'{jour}.json')
    stamp = instant(doc.get('capture'))
    if not stamp or not timedelta(0) <= now - stamp < FRAICHEUR_LIENS:
        if not repertoire_avis:
            return {}
        # W01 a pu lire le même répertoire public alors que W02 n'en a plus
        # besoin. Réutiliser cette preuve locale pour les avis, sans HTTP et
        # sans modifier le répertoire propriétaire des carrières.
        try:
            etat = lire(cache / AVIS_GENY_ETAT)
            doc = etat.get('repertoire') or {}
            stamp = instant(doc.get('capture'))
        except (OSError, ValueError, TypeError, AttributeError):
            return {}
        if etat.get('jour') != jour or not stamp or not timedelta(0) <= now - stamp < FRAICHEUR_LIENS:
            return {}
        if not isinstance(doc.get('liens'), dict):
            return {}
        liens = liens_repertoire(doc, course.get('hippodrome'), int(code.split('C')[1]), local.strftime('%H:%M:%S'))
        if liens:
            # TRACE_DIAGNOSTIC_GENY : preuve de liaison réemployée, pas de requête.
            print('AVIS_REEMPLOI_LIAISON_W01', engagement, len(liens), flush=True)
        return liens
    return liens_repertoire(doc, course.get('hippodrome'), int(code.split('C')[1]), local.strftime('%H:%M:%S'))


def actualiser(cache, now, fetch=charger, *, dates=None):
    from .echeances_production import pause_geny_active
    from .historiques_incrementaux import suspendre_geny
    from .cadence_geny import CadenceGeny, journaliser_refus
    from .planification_v20_2 import HORIZON_PREPARATION
    cadence = CadenceGeny(cache)
    if pause_geny_active(cache, now) or cadence.delai(now):
        return
    candidats = []
    minimum = datetime.min.replace(tzinfo=UTC)
    for offset in range(HORIZON_PREPARATION + 1):
        jour = (now.astimezone(PARIS).date() + timedelta(days=offset)).isoformat()
        if dates is not None and jour not in dates:
            continue
        courses = lire(cache / 'orchestration' / f'{jour}.json').get('courses', {})
        if not any((instant(c.get('depart')) or now) > now for c in courses.values()):
            continue
        fichier = cache / DOSSIER / f'{jour}.json'
        doc = lire(fichier)
        if (instant(doc.get('reprise')) or now) > now:
            continue
        candidat = instant(doc.get('tentative_utc')) or instant(doc.get('reprise')) or minimum
        candidats.append((candidat, jour, fichier, doc))
    if not candidats:
        return
    _, jour, fichier, doc = min(candidats, key=lambda x: x[1] if dates is not None else x[0:2])
    cadence.reserver(now)
    html, meta = fetch('chevaux/' + jour)
    fin = datetime.now(UTC)
    if meta.get('refus'):
        suspendre_geny(cache, {}, fin, meta['refus'], meta.get('reprise_au_plus_tot_utc'))
        journaliser_refus(fin, meta['refus'], flux='repertoire', client='http_direct',
                          route='chevaux/' + jour, mesure=meta)
    try:
        liens = repertoire(html, jour) if html else {}
    except (KeyError, ValueError, TypeError, AttributeError):
        liens = {}
    if liens:
        doc.update(capture=fin.isoformat(), liens=liens)
    doc.update(tentative_utc=now.isoformat(), reprise=(fin + timedelta(minutes=120 if liens else 30)).isoformat(), dernier_acces=meta)
    sauver(fichier, doc)
    cadence.terminer(fin, refus=bool(meta.get('refus')))
    print('REPERTOIRE_GENY', jour, meta['statut'], len(liens), meta, flush=True)


def champ_texte(objet, cle):
    valeur = objet.get(cle) if isinstance(objet, dict) else None
    return valeur.strip() if isinstance(valeur, str) else ''


def chrono_millisecondes(valeur):
    if not isinstance(valeur, str):
        return None
    match = re.fullmatch(r'(\d{2}):([0-5]\d):([0-5]\d)[,.](\d{3})', valeur)
    if not match:
        return None
    h, m, s, ms = map(int, match.groups())
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def distance_historique(course, participation):
    distance = course.get('distance')
    recul = participation.get('recul')
    if recul is None or recul == '':
        recul = 0
    if type(distance) is not int or distance <= 0 or type(recul) is not int:
        return ''
    corrigee = distance + recul
    if recul >= 0:
        return str(corrigee)
    # Certaines fiches indiquent un départ en avance sur la distance de
    # référence. Vérifier ce cas par le temps total et le chrono au km, sans
    # supposer qu'une donnée négative est valide ni revenir au parcours de base.
    km = chrono_millisecondes(participation.get('chrono'))
    total = chrono_millisecondes(participation.get('tempsTotal'))
    tolerance_m = 3  # chrono publié au dixième, temps total arrondi
    if (corrigee > 0 and km and total
            and abs(total * 1000 - km * corrigee) <= tolerance_m * km
            and abs(total * 1000 - km * distance) > tolerance_m * km):
        return str(corrigee)
    return ''


def officielle_du_doublon(entrees):
    """Version officielle d’une même sortie, sinon garder le rejet prudent."""
    if len(entrees) != 2:
        return None
    officielle, provisoire = sorted(
        entrees, key=lambda x: x['course'].get('etatCourse') != 'ARRIVEE_OFFICIELLE')
    def version(entree, etat):
        return (entree['course'].get('etatCourse') == etat
                and (entree.get('reunion') or {}).get('etatReunion') == etat)
    if not (version(officielle, 'ARRIVEE_OFFICIELLE')
            and version(provisoire, 'ARRIVEE_DEFINITIVE_EN_ATTENTE_VALIDATION')
            and (provisoire.get('reunion') or {}).get('nomReunion') == 'XX'
            and (officielle.get('reunion') or {}).get('nomReunion') not in (None, '', 'XX')):
        return None
    def sans(doc, cles):
        return {k: v for k, v in doc.items() if k not in cles}

    # Deux identifiants techniques diffèrent. Comparer tous les autres
    # champs sportifs (rang, chevaux, driver, réduction km, ferrures…).
    if (sans(officielle, {'id', 'course', 'reunion', 'tempsTotal', 'gainsCourse'})
            != sans(provisoire, {'id', 'course', 'reunion', 'tempsTotal', 'gainsCourse'})
            or sans(officielle['course'], {'id', 'etatCourse', 'typeEtatTerrain'})
            != sans(provisoire['course'], {'id', 'etatCourse', 'typeEtatTerrain'})
            or sans(officielle['reunion'], {'id', 'etatReunion', 'nomReunion'})
            != sans(provisoire['reunion'], {'id', 'etatReunion', 'nomReunion'})
            or any(officielle.get(k) is not None and provisoire.get(k) is not None
                   and officielle[k] != provisoire[k] for k in ('tempsTotal', 'gainsCourse'))):
        return None
    return officielle['course']['id']


def historique(html, cheval, stamp):
    ident = str(cheval['id'])
    (data,) = [data for _, data in requetes(html, 'ficheCheval', ident)]
    source = data['cheval']
    if str(source['id']) != ident or nom_normalise(source['nom']) != nom_normalise(cheval['nom']):
        raise ValueError('IDENTITE_NON_CONCORDANTE')
    from .sorties_pmu import INCIDENTS
    codes = {k: INCIDENTS[k] for k in ('ARRETE', 'TOMBE', 'DISTANCE', 'NON_CLASSE')}
    rows, ecarts = [], []
    ids = Counter(x['course']['id'] for x in data['performances'])
    for x in data['performances']:
        c = x['course']
        if str(x['cheval']['id']) != ident:
            raise ValueError('IDENTITE_NON_CONCORDANTE')

        def isoler(motif):
            ecarts.append(dict(course_geny=c['id'], date=c.get('dateHeureCourse'),
                               motif=motif, etat=c.get('etatCourse'), participation=x.get('etatParticipation'),
                               incident=x.get('incident'), rang=x.get('rang')))

        if not c['id'] or ids[c['id']] != 1:
            isoler('IDENTIFIANT_COURSE_AMBIGU')
            continue
        rang = x.get('rang')
        incident = x.get('incident')
        disqualification = DISQUALIFICATIONS_GENY.get(str(incident))
        # Les statuts d'engagement restent parfois figés sur une course
        # historique. La date et le résultat explicite font seuls foi ici.
        try:
            depart = datetime.fromisoformat(c['dateHeureCourse'])
        except (ValueError, KeyError, TypeError):
            isoler('DATE_NON_VERIFIEE')
            continue
        if not depart.tzinfo:
            depart = depart.replace(tzinfo=PARIS)
        date = champ_texte(x.get('reunion'), 'dateReunion')
        if not date and disqualification:
            date = depart.date().isoformat()
        if depart >= stamp or date != depart.date().isoformat():
            isoler('DATE_NON_VERIFIEE')
            continue
        if disqualification:
            rang = disqualification
        elif isinstance(incident, str) and incident in codes and rang in (0, None):
            rang = codes[incident]
        elif incident or not (
                (type(rang) is int and rang > 0)
                or (isinstance(rang, str) and rang.isdecimal() and int(rang) > 0)):
            isoler('INCIDENT_A_VERIFIER' if incident else 'SANS_RANG_NI_INCIDENT')
            continue
        discipline = {'MONTE': 'Monté', 'ATTELE': 'Attelé'}.get(champ_texte(c, 'specialite'))
        lieu = champ_texte(x.get('hippodrome'), 'nom')
        distance = distance_historique(c, x)
        prix = champ_texte(c, 'nomPrix')
        if not disqualification:
            if not lieu or not c.get('distance') or not discipline:
                isoler('PARCOURS_INCOMPLET')
                continue
            if not distance:
                isoler('DISTANCE_NON_VERIFIEE')
                continue
        # Conserver le résultat sportif sans inventer de distance ni de chrono.
        lieu = lieu or 'Inconnu'
        discipline = discipline or 'Inconnue'
        allocations = c.get('allocations')
        allocation = allocations.get('total') if isinstance(allocations, dict) else None
        row = dict(geny_parsing_version='JSON-1', date=date, hippodrome=lieu, discipline=discipline,
                   distance_m=distance, depart_trot=depart_historique_geny(c, x), classement=str(rang),
                   chrono='' if disqualification else x.get('redKm') or '',
                   ferrure=CODES.get(champ_texte(x, 'deferre'), ''), course_geny=c['id'],
                   driver_geny=champ_texte(x.get('jockey'), 'nom'), allocation_geny_eur=allocation or '',
                   cote_geny_historique=x.get('cote') or '', piste_geny=c.get('parcours') or '',
                   corde_geny=c.get('corde') or '', categorie_geny=c.get('classe') or '',
                   texte_source=f"{date} | {lieu} | {discipline} | {distance} | {prix} | {rang}")
        if disqualification and not distance:
            row['incident_geny'] = incident
        rows.append(row)
    # Ne réduire le compte attendu que si le total brut lui-même concorde
    # et si chaque doublon provisoire est prouvé par sa version officielle.
    groupes = {}
    for row in rows:
        groupes.setdefault(' '.join(row['texte_source'].casefold().split()), []).append(row)
    entrees = {x['course']['id']: x for x in data['performances'] if ids[x['course']['id']] == 1}
    annonce = data['nbPerformances']
    compte_brut_concordant = type(annonce) is int and annonce == len(data['performances'])
    doublons, valides = [], []
    for groupe in groupes.values():
        if len(groupe) == 1:
            valides.extend(groupe)
            continue
        officielle = officielle_du_doublon([entrees[r['course_geny']] for r in groupe]) if compte_brut_concordant else None
        for row in groupe:
            if officielle == row['course_geny']:
                valides.append(row)
            elif officielle is not None:
                doublons.append(dict(course_geny=row['course_geny'], course_officielle_geny=officielle,
                                     date=row['date']))
            else:
                ecarts.append(dict(course_geny=row['course_geny'], date=row['date'],
                                   motif='LIGNE_AMBIGUE', texte_source=row['texte_source']))
    rows = valides
    if not rows:
        if not ecarts and data.get('nbPerformances') == 0:
            raise ValueError('AUCUN_DEPART_GENY')
        raise ValueError('AUCUNE_PERFORMANCE')
    doc = dict(naissance=source.get('dateNaissance'), identifiant_cheval=ident, nom=source['nom'], source_url=cheval['url_geny'],
               extrait_utc=stamp.isoformat(), nombre_annonce_geny=annonce,
               nombre_extrait=len(rows), performances=rows, performances_isolees=ecarts)
    if doublons:
        doc.update(nombre_annonce_geny_brut=annonce, nombre_annonce_geny=annonce-len(doublons),
                   doublons_geny_verifies=doublons)
    return doc


def collecter(horse, out, *, cache_avis=None):
    from .liens_geny_course import url_fiche_canonique
    cheval = dict(horse['geny'])
    url = cheval['url_geny'] = url_fiche_canonique(cheval['url_geny'])
    html, meta = charger(url.split('.com/', 1)[1])
    out.mkdir(parents=True, exist_ok=True)
    sauver(out/'http_geny.json', meta)
    rapport = dict(dossier=str(out), statut=meta['statut'], complet=False)
    if not html:
        return rapport
    if cache_avis is not None:
        from .avis_reemploi import reutiliser
        stamp = datetime.now(UTC)
        try:
            rapport['avis_reemploi'] = reutiliser(
                cache_avis, horse, html, url, stamp, maintenant=stamp)
        except Exception as exc:
            # Aucun incident avis ne bloque la carrière.
            rapport['avis_reemploi'] = f'ERREUR_AVIS: {type(exc).__name__}'
    try:
        doc = historique(html, cheval, datetime.now(UTC))
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        if str(exc) == 'AUCUN_DEPART_GENY':
            return dict(rapport, statut='AUCUN_DEPART_GENY', nombre_annonce_geny=0,
                        nombre_extrait=0, motifs=['AUCUN_DEPART_GENY'])
        return dict(rapport, statut='STRUCTURE_NON_VALIDEE', motifs=[str(exc)[:100]])
    annee = horse.get('annee_naissance_pmu')
    if annee and doc.get('naissance') and str(annee) != doc['naissance'][:4]:
        return dict(rapport, statut='ANNEE_NAISSANCE_NON_CONCORDANTE')
    statut, motifs = classifier(doc)
    doc.update(statut=statut, complet=statut == 'COMPLET')
    sauver(out/'historique_geny.json', doc)
    return dict(rapport, geny=cheval, identite_verifiee=True, statut=statut, motifs=motifs,
                complet=doc['complet'], nombre_annonce_geny=doc['nombre_annonce_geny'],
                nombre_extrait=doc['nombre_extrait'])


if __name__ == '__main__':
    import argparse
    from .historiques_incrementaux import dates_identites_en_attente
    from .echeances_production import protection_jalons
    from .persistance_production import publier
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--identites-en-attente', action='store_true')
    args = parser.parse_args()
    cache = Path('cache_pmu')
    now = datetime.now(UTC)
    if not protection_jalons(cache, now):
        dates = dates_identites_en_attente(cache, now) if args.identites_en_attente else None
        actualiser(cache, now, dates=dates)
        publier(cache, chemins=(DOSSIER, 'etat_persistant.json'), message='Geny : répertoire des prochaines courses')
