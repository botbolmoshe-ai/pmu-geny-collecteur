"""Rapprocher les preuves Geny et le registre courant, sans modifier les archives."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
import re

from dashboard.trot_analytics.correspondance_geny import AMBIGUE, CHAMP, CONFIRMEE
from dashboard.trot_analytics.dates import PARIS, afficher_instant, meme_date_sheets
from .controle_historique import classifier
from .controle_sync_sheets import cle_sportive
from .sorties_pmu import (STATUTS_PMU_CONFIRMES, CONFIRME, PREUVES, SORTIES, conditions, contexte_sortie,
                          lire_sorties_pour_collecte, resultat_geny)
from .historiques_incrementaux import QUEUE, course_geny_connue, instant, lire
from .controle_transmission_geny import lire_snapshot
from .identites_chevaux import (IndexGeny, TentativesGeny, canoniser_ligne,
                                champs_correspondance_geny, qualifier_observation,
                                source_identifiant)
from .liaison_chevaux_v22 import nom_normalise

CHAMPS_HISTORIQUE = frozenset({
    'historique_statut', 'historique_nb_courses_datees', 'historique_maj_utc',
})
COURSE_KEY = re.compile(r'(\d{4}-\d{2}-\d{2})\|[^|]+\|(R\d+C\d+)')


def correspondances_dai_enrichies(attendues, publiees):
    """Relire une disqualification déjà publiée, malgré un champ source désormais vide."""
    par_contexte = defaultdict(list)
    for key in publiees:
        par_contexte[key[:4]].append(key)
    contextes_attendus = Counter(key[:4] for key in attendues)
    reconnues = set()
    for key in attendues - publiees:
        contexte = key[:4]
        candidates = par_contexte[contexte]
        if (key[5] != 'DAI' or contextes_attendus[contexte] != 1
                or len(candidates) != 1 or not key[3]):
            continue
        canonique = candidates[0]
        if canonique[5] != key[5]:
            continue
        # Seules une distance ou un chrono absents dans la nouvelle capture
        # peuvent être complétés par la ligne déjà relue, jamais une divergence.
        if (all(not key[i] or key[i] == canonique[i] for i in (4, 6))
                and any(not key[i] and canonique[i] for i in (4, 6))):
            reconnues.add(key)
    return reconnues


class ReconciliationHistoriques:
    def __init__(self, cache, historique_publie, *, now=None):
        self.cache = cache
        self.now = now or datetime.now(timezone.utc)
        self.index = IndexGeny(cache)
        self.tentatives = TentativesGeny(cache, self.now)
        self.passages_w02 = defaultdict(list)
        chevaux = lire_snapshot(cache / QUEUE).get('chevaux')
        for horse in chevaux.values() if isinstance(chevaux, dict) else ():
            if not isinstance(horse, dict):
                continue
            echec = horse.get('dernier_echec_collecte') or {}
            stamp = instant(echec.get('utc'))
            if echec.get('statut') and stamp and stamp <= self.now:
                key = (horse.get('engagement'), str(horse.get('numero') or ''),
                       nom_normalise(horse.get('nom')), str(horse.get('id_pmu') or ''))
                if all(key):
                    self.passages_w02[key].append((horse, echec, stamp))
        self.course = lru_cache(maxsize=None)(self.course)
        self.historique = lru_cache(maxsize=None)(self.historique)
        self.journal = lire(cache/'etat_persistant.json').get('chevaux', {})
        self.publications = defaultdict(set)
        self.sorties_pmu_confirmees = defaultdict(list)
        self.sorties_pmu_officielles = defaultdict(set)
        self._archives_pmu = {}
        for original in historique_publie:
            if original.get('cle_sortie_pmu') and original.get('statut_verification') != CONFIRME:
                if original.get('statut_verification') in STATUTS_PMU_CONFIRMES and self.sortie_pmu_attestee(original):
                    ident = str(original['identifiant_cheval'])
                    self.sorties_pmu_officielles[ident].add(cle_sportive(original))
                continue
            row = canoniser_ligne(original)
            ident = str(row.get('identifiant_cheval') or '')
            nom = row.get('cheval')
            url = row.get('url_source_geny') or row.get('source_url')
            if ident != str(original.get('identifiant_cheval') or ''):
                url = qualifier_observation({'id': original.get('identifiant_cheval'),
                    'nom': nom, 'source_url': original.get('source_url')}).get('url_geny')
            self.index.ajouter(nom, ident, url, 'SHEETS_SOURCE_GENY')
            key = cle_sportive(row)
            if key and row.get('cle_performance'):
                nom_canonique = nom_normalise(nom)
                self.publications[ident].add((nom_canonique, key))
                cle_pmu = original.get('cle_sortie_pmu')
                id_pmu = original.get('id_cheval_pmu')
                if cle_pmu and id_pmu and original.get('statut_verification') == CONFIRME:
                    self.sorties_pmu_confirmees[key[:4]].append((nom_canonique, key, cle_pmu, id_pmu))

    def sortie_pmu_attestee(self, row):
        """Une sortie PMU relue dans Sheets peut compter sans confirmation Geny."""
        cle = row.get('cle_sortie_pmu')
        match = re.fullmatch(r'PMU\|(\d{4}-\d{2}-\d{2}_R\d+C\d+)\|([^|]+)', str(cle))
        if (not match or not row.get('cle_performance') or not cle_sportive(row)
                or row.get('motif_verification_sortie') or str(row.get('id_cheval_pmu')) != match[2]):
            return False
        code = match[1]
        if code not in self._archives_pmu:
            doc = lire(self.cache / SORTIES / f'{code}.json')
            depart = instant(doc.get('depart'))
            resultats = lire_sorties_pour_collecte(self.cache, code, self.now, depart, document=doc) if depart else {}
            self._archives_pmu[code] = (doc, {r['cle']: r for r in resultats.values()})
        doc, index = self._archives_pmu[code]
        sortie = index.get(cle)
        return bool(sortie and sortie.get('id_geny') and
                    str(sortie['id_geny']) == str(row.get('identifiant_cheval')) and
                    nom_normalise(sortie['nom']) == nom_normalise(row.get('cheval')) and
                    row.get('source_sortie_pmu') == sortie['source'] and
                    contexte_sortie(doc) == contexte_sortie(row) and
                    conditions({**doc, **sortie}) == conditions(row) and
                    resultat_geny(row) == sortie['classement'])

    def correspondances_distance_pmu(self, ident, attendues, publiees):
        """Reconnaître une sortie déjà publiée avec son handicap PMU attesté."""
        manquantes = attendues - publiees
        if not manquantes:
            return set()
        contextes_attendus = Counter(key[:4] for key in attendues)
        contextes_publies = Counter(key[:4] for key in publiees)
        reconnues = set()
        for key in manquantes:
            contexte = key[:4]
            candidates = self.sorties_pmu_confirmees.get(contexte, ())
            if (contextes_attendus[contexte] != 1 or contextes_publies[contexte] != 1
                    or len(candidates) != 1):
                continue
            nom, canonique, cle, id_pmu = candidates[0]
            if (canonique not in publiees or nom not in self.index.noms_par_id[ident]
                    or canonique[5:] != key[5:]):
                continue
            match = re.fullmatch(r'PMU\|(\d{4}-\d{2}-\d{2}_R\d+C\d+)\|([^|]+)', str(cle))
            if not match or match[1].split('_')[0] != key[1] or match[2] != str(id_pmu):
                continue
            observations = lire(self.cache / PREUVES / ident / f'{match[1]}.json').get('observations', ())
            preuve = next((p for p in reversed(observations) if p.get('cle_sortie_pmu') == cle), {})
            perfs = preuve.get('performances', ())
            verifie = instant(preuve.get('verifie_utc'))
            if (preuve.get('motif') != '' or not verifie or verifie > self.now
                    or not key[4] or preuve.get('distance_base_pmu') != key[4]
                    or source_identifiant(ident, preuve.get('source')) != 'geny'
                    or len(perfs) != 1):
                continue
            perf = perfs[0]
            if cle_sportive({**perf, 'identifiant_cheval': ident,
                             'date_course_historique': perf.get('date')}) == key:
                reconnues.add(key)
        return reconnues

    def course(self, engagement):
        return (course_geny_connue(self.cache, engagement),
                lire(self.cache/'partants_actuels'/f'{engagement}.json').get('chevaux', {}))

    def historique(self, ident):
        doc = lire(self.cache/'historiques'/ident/'historique_geny.json')
        partial = lire(self.cache/'historiques_partiels'/ident/'historique_geny.json')
        journal = self.journal.get(ident, {})
        nom = doc.get('nom') or journal.get('nom') or partial.get('nom')
        if nom and nom_normalise(nom) not in self.index.noms_par_id[ident]:
            return ('GENY_IDENTIFIE_CARRIERE_MANQUANTE', 0, '',
                    'Nom de la capture en conflit avec l’identité Geny.')
        keys = {key for name, key in self.publications.get(ident, ())
                if name in self.index.noms_par_id[ident]}
        stamp = instant(doc.get('extrait_utc'))
        total = doc.get('nombre_annonce_geny')
        valide = (doc.get('statut') == 'COMPLET' and stamp and stamp <= self.now
                  and type(total) is int and total >= 0
                  and str(doc.get('identifiant_cheval', ident)) == ident
                  and source_identifiant(ident, doc.get('source_url')) == 'geny'
                  and classifier(doc)[0] == 'COMPLET')
        if valide:
            reserve = bool(doc.get('tolerance_ecart_unitaire'))
            total_capture = doc['nombre_extrait'] if reserve else total
            attendues = {cle_sportive({'identifiant_cheval': ident,
                'date_course_historique': perf['date'], **perf}) for perf in doc['performances']}
            if None in attendues or len(attendues) != total_capture:
                return ('HISTO_PARTIEL_GENY', len(keys), stamp.isoformat(),
                        f'{len(attendues)}/{total} signatures sportives distinctes dans la capture Geny. '
                        'Vérifier les variantes source avant toute nouvelle publication.')
            enrichies = correspondances_dai_enrichies(attendues, keys)
            relues = ((attendues & keys) | enrichies
                      | self.correspondances_distance_pmu(ident, attendues, keys))
            pmu = self.sorties_pmu_officielles.get(ident, ())
            # Comparer la date et les conditions sportives, sans exiger la même provenance.
            def contexte(key):
                row = dict(zip(('identifiant_cheval', 'date_course_historique', 'hippodrome',
                                'discipline', 'distance_m', 'classement'), key[:6]))
                return contexte_sortie(row), conditions(row), resultat_geny(row)
            dates_geny = {k[1] for k in keys}
            pmu_par_date = defaultdict(set)
            for key in pmu:
                pmu_par_date[key[1]].add(contexte(key))
            dates_attendues = Counter(k[1] for k in attendues)
            rapprochees = {key for key in attendues - relues
                           if key[1] not in dates_geny and dates_attendues[key[1]] == 1
                           and pmu_par_date[key[1]] == {contexte(key)}}
            relues |= rapprochees
            manquantes = attendues - relues
            if not manquantes:
                dates_documentees = dates_geny | set(dates_attendues)
                additions = {jour for jour, contextes in pmu_par_date.items()
                             if jour not in dates_documentees and len(contextes) == 1}
                total_documente = len(keys) + len(rapprochees) + len(additions)
                suffixe = ''
                if enrichies:
                    suffixe += f' {len(enrichies)} disqualification(s) déjà publiée(s) avec champs enrichis.'
                if rapprochees:
                    suffixe += f' {len(rapprochees)} sortie(s) rapprochée(s) via PMU.'
                if additions:
                    suffixe += f' {len(additions)} sortie(s) officielle(s) PMU complémentaire(s).'
                if reserve:
                    return ('HISTO_OK_AVEC_RESERVE', total_documente, stamp.isoformat(),
                            f'{total_capture}/{total} performances Geny relues dans Sheets. '
                            'Écart stable d’une ligne sur deux collectes ; aucune ligne inventée.' + suffixe)
                return ('HISTO_OK_NOM_ID', total_documente, stamp.isoformat(),
                        f'Capture Geny validée et relue dans Sheets ({total}/{total}).' + suffixe)
            return ('HISTO_PUBLICATION_EN_ATTENTE', len(keys), stamp.isoformat(),
                    f'Capture Geny validée le {afficher_instant(stamp)} (Paris). '
                    f'{len(relues)}/{total_capture} performances de la capture relues dans Sheets. Reprendre la publication.')
        partielle = (partial.get('identite_verifiee') is True
                     and str(partial.get('identifiant_cheval', ident)) == ident
                     and source_identifiant(ident, partial.get('source_url')) == 'geny'
                     and (partielle_utc := instant(partial.get('extrait_utc')))
                     and partielle_utc <= self.now and bool(partial.get('performances')))
        if keys or partielle:
            return ('HISTO_PARTIEL_GENY', len(keys), partielle_utc.isoformat() if partielle else '',
                    'Vérifier le total source et les champs obligatoires de la carrière.')
        return ('GENY_IDENTIFIE_CARRIERE_MANQUANTE', 0, '',
                'Identité confirmée. Collecter la carrière via la file existante.')

    def diagnostiquer(self, row, *, nom_repris=False):
        key, number = row.get('course_key', ''), str(row.get('numero') or '')
        name = row.get('cheval', '')
        match = COURSE_KEY.fullmatch(key)
        if not match or not number or not nom_normalise(name):
            return {}
        date, code = match.groups()
        engagement = f'{date}_{code}'
        cid, participants = self.course(engagement)
        pmu = participants.get(number, {})
        if nom_normalise(pmu.get('nom')) != nom_normalise(name):
            pmu = {}
        pmu_id = pmu.get('id_pmu') or row.get('_id_pmu_correspondance')
        age = str(pmu.get('age_ans') or row.get('age_ans') or '')
        year = int(date[:4]) - int(age) if age.isdigit() else None
        link, method = self.index.resoudre(name, cid, number, nom_repris=nom_repris,
                                           annee=year, id_pmu=pmu_id)
        ident = link.get('id')
        observations = self.passages_w02.get((engagement, number, nom_normalise(name), str(pmu_id or '')), ())
        passage = None
        if not nom_repris and method != 'NOM_AMBIGU' and len(observations) == 1:
            horse, echec, controle = observations[0]
            fiche = horse.get('geny') or {}
            fiche_id = str(fiche.get('id') or '')
            if (echec['statut'] == 'AUCUN_DEPART_GENY' and controle.astimezone(PARIS).date().isoformat() == date
                    and fiche_id == str(horse.get('id') or '')
                    and (not ident or str(ident) == fiche_id)
                    and source_identifiant(fiche_id, fiche.get('url_geny')) == 'geny'
                    and nom_normalise(fiche.get('nom')) == nom_normalise(name)):
                passage = controle
                if not ident:
                    ident, method = fiche_id, 'FICHE_GENY_CONTROLEE_W02'
                    link = {**fiche, 'preuve': 'Contrôle W02'}
        tentative = self.tentatives.retrouver(engagement, number, name, pmu_id)
        result = champs_correspondance_geny(tentative, pmu_id, ident, method)
        if ident:
            statut, count, stamp, action = self.historique(ident)
            if statut == 'HISTO_OK_NOM_ID' and method == 'NOM_EXACT_UNIQUE':
                statut = 'HISTO_OK_NOM'
            reason = f"Geny {ident} · {method} · {link['preuve']}\n{link['url_geny']}"
        else:
            statut = 'HISTO_AMBIGU' if result[CHAMP] == AMBIGUE else 'HISTO_NON_COLLECTE'
            count, stamp = 0, ''
            reason = result['_note_correspondance_geny']
            action = ('Contrôler les candidats et le contexte PMU avant la collecte.'
                      if result[CHAMP] == AMBIGUE else
                      'Reprendre la résolution dans la file existante à partir des preuves de course disponibles.')
        if passage and statut == 'GENY_IDENTIFIE_CARRIERE_MANQUANTE':
            statut, stamp = 'HISTO_AUCUN_DEPART_GENY', passage.isoformat()
            action = f'Geny annonçait zéro performance au contrôle W02 du {afficher_instant(stamp)} (Paris).'
        elif not nom_repris and len(observations) == 1 and statut in (
                'HISTO_NON_COLLECTE', 'HISTO_PARTIEL_GENY', 'GENY_IDENTIFIE_CARRIERE_MANQUANTE'):
            _, echec, controle = observations[0]
            action += f" Dernier contrôle W02 : {echec['statut']} · {afficher_instant(controle)} (Paris)."
        result.update(course_key=key, numero=number, historique_statut=statut,
                      historique_nb_courses_datees=count, historique_maj_utc=stamp,
                      _note_correspondance_geny='\n'.join(filter(None, (reason, action))))
        return result

    def participations(self, existing, incoming):
        def cle(row):
            return f"{row.get('course_key')}|{row.get('numero')}"
        observed = Counter(cle(row) for row in existing if row.get('cheval'))
        before = {cle(row): row for row in existing if row.get('cheval')}
        rows = dict(before)
        for key, row in incoming.items():
            if row.get('cheval'):
                rows[key] = {**rows.get(key, {}), **row}
        names = Counter((r.get('course_key'), nom_normalise(r.get('cheval'))) for r in rows.values())
        diagnostics = {}
        anomalies = Counter()
        for key, row in rows.items():
            if observed[key] > 1:
                anomalies['cle_participation_ambigue'] += 1
                continue
            repeated = names[row.get('course_key'), nom_normalise(row.get('cheval'))] > 1
            if result := self.diagnostiquer(row, nom_repris=repeated):
                diagnostics[key] = result
        for key, result in diagnostics.items():
            if observed[key] != 1:
                continue
            compter_ecart(anomalies, before[key], result)
        return diagnostics, anomalies


    def publications_a_reprendre(self):
        return [ident for ident in self.journal
                if self.historique(ident)[0] == 'HISTO_PUBLICATION_EN_ATTENTE']

    def stock_entry(self, horse):
        from .rattrapage_historiques import contexte_verifiable, engagement_canonique

        name = horse.get('nom', '')
        engagement = engagement_canonique(horse.get('engagement'))
        number = str(horse.get('numero') or '')
        ident = str(horse.get('id') or '')
        diagnostic = {}
        if contexte_verifiable(horse):
            day, code = engagement.split('_')
            diagnostic = self.diagnostiquer({'course_key': f'{day}|Stock|{code}',
                'numero': number, 'cheval': name, '_id_pmu_correspondance': horse.get('id_pmu')})
        if (not diagnostic.get('_id_geny_correspondance') and diagnostic.get(CHAMP) != AMBIGUE
                and not horse.get('conflit_identite') and not horse.get('identifiant_externe_non_reconcilie')):
            link, method = self.index.resoudre(name, annee=horse.get('annee_naissance_pmu'),
                                               id_pmu=horse.get('id_pmu'))
            if link or method == 'NOM_AMBIGU':
                gid = link.get('id', '')
                tentative = self.tentatives.retrouver(engagement, number, name, horse.get('id_pmu'))
                diagnostic = champs_correspondance_geny(tentative, horse.get('id_pmu'), gid, method)
                if gid:
                    status, count, stamp, action = self.historique(gid)
                    diagnostic.update(historique_statut=status, historique_nb_courses_datees=count,
                                      historique_maj_utc=stamp, _note_correspondance_geny=action)
        geny = horse.get('geny') or {}
        ident = ident or str(geny.get('id') or '')
        if (not diagnostic.get('_id_geny_correspondance') and not horse.get('conflit_identite')
                and not horse.get('identifiant_externe_non_reconcilie') and diagnostic.get(CHAMP) != AMBIGUE
                and source_identifiant(ident, geny.get('url_geny')) == 'geny'
                and ident in self.index.noms[nom_normalise(name)]):
            status, count, stamp, action = self.historique(ident)
            diagnostic = {CHAMP: CONFIRMEE, 'historique_statut': status,
                          'historique_nb_courses_datees': count, 'historique_maj_utc': stamp,
                          '_id_geny_correspondance': ident, '_note_correspondance_geny': action}
        if diagnostic:
            return diagnostic
        tentative = self.tentatives.retrouver(engagement, number, name, horse.get('id_pmu'))
        return champs_correspondance_geny(tentative, horse.get('id_pmu'), None,
                                           'NOM_AMBIGU' if horse.get('conflit_identite') else None)

    def stock(self):
        from .rattrapage_historiques import engagement_canonique

        targets = lire(self.cache/'rattrapage_historiques/etat.json').get('chevaux', {})
        return {key: {'nom': horse.get('nom', ''), 'engagement': engagement_canonique(horse.get('engagement')),
                      'numero': str(horse.get('numero') or ''),
                      'cible_equivalente_a': horse.get('cible_equivalente_a'), **self.stock_entry(horse)}
                for key, horse in targets.items()}


def compter_ecart(counts, ancien, courant):
    if ancien.get(CHAMP) != courant[CHAMP]:
        counts['correspondance'] += 1
    if ancien.get('historique_statut') != courant['historique_statut']:
        counts['statut_historique'] += 1
    if str(ancien.get('historique_nb_courses_datees') or '0') != str(courant['historique_nb_courses_datees']):
        counts['nombre_performances'] += 1
    if not meme_date_sheets('historique_maj_utc', ancien.get('historique_maj_utc') or '',
                            courant['historique_maj_utc']):
        counts['date_capture'] += 1
    if (courant[CHAMP] == CONFIRMEE and courant['historique_nb_courses_datees'] > 0
            and ancien.get('historique_statut') == 'HISTO_NON_COLLECTE'):
        counts['historique_publie_affiche_absent'] += 1
