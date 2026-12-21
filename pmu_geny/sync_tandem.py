"""Projection W:X des tandems, à partir de l'historique déjà publié."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from urllib.parse import quote

from .identite_driver import identite_driver


TAB = 'Tandem cheval–driver'
HIST = 'Historique chevaux'
GID = 812026220
TITRES = ['Tandem qui ressort · Victoires', 'Tandem qui ressort · Podiums']
SIGLES = {'attele': 'Attelé', 'monté': 'Monté', 'monte': 'Monté', 'attelé': 'Attelé'}
NON_PARTANTS = {'np', 'non partant', 'non-partant', 'non_partant', 'forfait'}


def discipline(valeur):
    return SIGLES.get(str(valeur or '').strip().casefold().removeprefix('trot_'))


def date_course(valeur):
    if isinstance(valeur, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(valeur))
    try:
        return date.fromisoformat(str(valeur))
    except ValueError:
        return None


def chevaux_cibles(partants):
    cibles = {}
    for ligne in partants:
        ident = str(ligne.get('_id_geny_correspondance') or '').strip()
        type_course = discipline(ligne.get('discipline'))
        jour = date_course(ligne.get('date_course'))
        nom = str(ligne.get('cheval') or '').strip()
        if not (ident.isascii() and ident.isdecimal() and type_course and jour and nom
                and ligne.get('non_partant') == 'PARTANT'):
            continue
        cle = (ident, type_course)
        if cle not in cibles or jour > cibles[cle][0]:
            cibles[cle] = (jour, nom)
    return cibles


def actualiser_nouvelles_courses(engine, partants, jour):
    """Un reçu par engagement et cheval, restauré par la persistance W01 existante.

    Une preuve absente n'entraîne pas un nouveau balayage à chaque version du
    même pronostic. Si l'identité est établie plus tard, le nouvel ID reste dû.
    Un échec de lecture/écriture, lui, ne produit aucun reçu.
    """
    from .echeances_production import lire, sauver

    chemin = engine.cache / 'orchestration/tandem_publications.json'
    date_min = jour - timedelta(days=7)
    recus = {cle: date_
             for cle, date_ in lire(chemin).items()
             if (date_course(date_) or date.min) >= date_min}
    a_actualiser = {}
    for ligne in partants:
        cibles = chevaux_cibles([ligne])
        course = str(ligne.get('rncn') or '').strip()
        if not cibles or not course:
            continue
        (ident, type_course), (date_engagement, _) = next(iter(cibles.items()))
        cle = f'{date_engagement}|{course}|{ident}|{type_course}'
        if cle not in recus:
            a_actualiser[cle] = ligne
    if not a_actualiser:
        return 0
    n = actualiser(engine, chevaux_cibles(a_actualiser.values()))
    recus.update((cle, cle.split('|', 1)[0]) for cle in a_actualiser)
    sauver(chemin, recus)
    return n


def taux(n, d):
    return f'{100*n/d:.1f}'.rstrip('0').rstrip('.').replace('.', ',') + ' %'


def comparer(lignes, date_limite):
    """Prendre uniquement les sorties datées avant la prochaine course et sans doublon."""
    uniques = {}
    ambigues = set()
    for ligne in lignes:
        jour = date_course(ligne[2])
        rang = str(ligne[6] or '').strip().casefold()
        if not jour or jour >= date_limite or rang in NON_PARTANTS:
            continue
        # Une sortie quotidienne suffit : privilégier l'absence de signal
        # lorsqu'un doublon journalier contredit le rang ou le driver.
        nom = str(ligne[16] or '').strip()
        driver = identite_driver(nom)
        if jour in ambigues:
            continue
        if jour in uniques:
            ancien, identite, _ = uniques[jour]
            if ((ancien and rang and ancien != rang)
                    or (identite and driver and identite != driver)):
                del uniques[jour]
                ambigues.add(jour)
                continue
            if ancien and (identite or not driver):
                continue
        uniques[jour] = (rang, driver, nom)
    if ambigues or any(not rang for rang, _, _ in uniques.values()):
        return None
    if not uniques:
        return None
    duo = defaultdict(list)
    for rang, driver, nom in uniques.values():
        if driver:
            duo[driver].append((rang, nom))
    total = len(uniques)
    # Ne pas comparer un duo à des sorties dont le driver est inconnu : le
    # dénominateur « reste » pourrait en réalité contenir ses propres courses.
    if sum(map(len, duo.values())) != total:
        return None
    reponse = []
    for positifs, libelle in [({'1'}, 'victoires'), ({'1', '2', '3'}, 'podiums')]:
        total_ok = sum(r in positifs for r, _, _ in uniques.values())
        candidats = []
        for valeurs in duo.values():
            n = len(valeurs)
            ok = sum(r in positifs for r, _ in valeurs)
            reste = total - n
            autre = total_ok - ok
            if n < 3 or reste < 3 or ok < 2 or ok * reste <= autre * n:
                continue
            nom = Counter(p for _, p in valeurs).most_common(1)[0][0]
            candidats.append((ok, ok / n, n, nom, autre, reste))
        if not candidats:
            reponse.append('')
            continue
        ok, _, n, nom, autre, reste = max(candidats)
        reponse.append(f'{nom} : {ok}/{n} ({taux(ok,n)}) · reste {autre}/{reste} '
                       f'({taux(autre,reste)}) · {n}/{total} sorties ensemble '
                       f'({taux(n,total)}) · {total_ok}/{total} {libelle} sur sorties carrière '
                       f'({taux(total_ok,total)})')
    return reponse


def valeurs(engine, plage):
    chemin = quote(plage, safe="!:'")
    return engine.check(engine.session.get(engine.base + '/values/' + chemin,
                        params={'valueRenderOption': 'UNFORMATTED_VALUE'},
                        timeout=12)).get('values', [])


def blocs(cibles):
    debut = fin = None
    for i in sorted(cibles):
        if fin is None or i - fin > 6:
            if fin is not None:
                yield debut, fin
            debut = i
        fin = i
    if fin is not None:
        yield debut, fin


def actualiser(engine, cibles):
    if not cibles:
        return 0
    # Ne toucher qu'aux lignes déjà identifiées dans cet onglet : les
    # informations manuelles A:V, les en-têtes et les formats sont intacts.
    colonnes = valeurs(engine, f"'{TAB}'!B5:C")
    if not colonnes or colonnes[0] != ['ID historique', 'Discipline']:
        raise ValueError('Structure Tandem inconnue')
    numeros = defaultdict(list)
    for numero, ligne in enumerate(colonnes[1:], 6):
        if len(ligne) == 2:
            cle = (str(ligne[0]).strip(), discipline(ligne[1]))
            if cle in cibles:
                numeros[cle].append(numero)
    actives = {cle: ns[0] for cle, ns in numeros.items() if len(ns) == 1}
    nouvelles = cibles.keys() - numeros.keys()
    retenues = actives.keys() | nouvelles
    if not retenues:
        return 0
    existants = valeurs(engine, f"'{TAB}'!W5:X")
    if not existants or existants[0] != TITRES:
        raise ValueError('Colonnes comparatives Tandem inconnues')
    id_cibles = {id_ for id_, _ in retenues}
    index = valeurs(engine, f"'{HIST}'!A1:A")
    if not index or index[0] != ['identifiant_cheval']:
        raise ValueError('Structure Historique inconnue')
    positions = {i: str(l[0]).strip() for i, l in enumerate(index[1:], 2)
                 if l and str(l[0]).strip() in id_cibles}
    historique = defaultdict(list)
    plages = list(blocs(positions))
    for debut in range(0, len(plages), 35):
        batch = plages[debut:debut + 35]
        reponse = engine.check(engine.session.get(engine.base + '/values:batchGet',
            params=[('valueRenderOption', 'UNFORMATTED_VALUE')]
                + ([('ranges', f"'{HIST}'!A1:Q1")] if debut == 0 else [])
                + [('ranges', f"'{HIST}'!A{a}:Q{b}") for a, b in batch],
            timeout=12)).get('valueRanges', [])
        if debut == 0 and reponse:
            entetes = reponse.pop(0).get('values', [[]])[0]
            attendus = {0: 'identifiant_cheval', 2: 'date_course_historique',
                        4: 'discipline', 6: 'classement', 16: 'Geny · Driver / Jockey'}
            if any(i >= len(entetes) or entetes[i] != titre for i, titre in attendus.items()):
                raise ValueError('Colonnes historiques déplacées')
        if len(reponse) != len(batch):
            raise ValueError('Historique ciblé incomplet')
        for (a, b), partie in zip(batch, reponse):
            lignes = partie.get('values', [])
            if len(lignes) != b - a + 1:
                raise ValueError('Historique ciblé déplacé')
            for n, ligne in enumerate(lignes, a):
                if n not in positions:
                    continue
                if not ligne or str(ligne[0]).strip() != positions[n]:
                    raise ValueError('Identité historique déplacée')
                ligne = (ligne + [''] * 17)[:17]
                cle = (positions[n], discipline(ligne[4]))
                if cle in retenues:
                    historique[cle].append(ligne)
    modifications = []
    for cle, n in actives.items():
        comparatif = comparer(historique[cle], cibles[cle][0])
        if comparatif is None:
            continue
        avant = existants[n-5] if n-5 < len(existants) else []
        for j, champ in enumerate(comparatif):
            if champ != (avant[j] if j < len(avant) else ''):
                col = 'WX'[j]
                modifications.append({'range': f"'{TAB}'!{col}{n}", 'values': [[champ]]})
    if modifications:
        engine.check(engine.session.post(engine.base + '/values:batchUpdate',
            json={'valueInputOption': 'RAW', 'data': modifications}, timeout=12))
    ajouts = []
    for cle in sorted(nouvelles):
        jour, nom = cibles[cle]
        comparaison = comparer(historique[cle], jour)
        if comparaison and any(comparaison):
            ident, type_course = cle
            ajouts.append([nom, ident, type_course] + [''] * 19 + comparaison)
    if ajouts:
        proprietes = engine.metadata().get(TAB, {})
        if proprietes.get('sheetId') != GID:
            raise ValueError('Onglet Tandem différent du registre')
        engine.check(engine.session.post(engine.base + ':batchUpdate', json={'requests': [{
            'appendCells': {'sheetId': GID, 'fields': 'userEnteredValue', 'rows': [
                {'values': [{'userEnteredValue': {'stringValue': x}} if x else {} for x in ligne]}
                for ligne in ajouts]}
        }]}, timeout=12))
    return len(modifications) + sum(bool(champ) for ligne in ajouts for champ in ligne[22:])
