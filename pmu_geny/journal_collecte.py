"""Restitution métier des collectes et publications Geny."""
from collections import Counter, defaultdict
from datetime import date
import os

from dashboard.trot_analytics.dates import afficher_instant


class JournalCollecte:
    def __init__(self, cache, state, now, *, phase, suivi=None, associations=None, rattrapage=False):
        from .historiques_incrementaux import instant, lire
        from dashboard.trot_analytics.dates import PARIS

        self.cibles = {}
        self.traites = set()
        self.lignes = {}
        self.ajouts = 0
        self.cellules = 0
        self.ferrures = 0
        self.declencheur = os.getenv('GITHUB_EVENT_NAME', 'commande locale')
        self.debut = now
        self.phase = phase
        self.rattrapage = rattrapage
        self.instant = instant
        chevaux = state['chevaux']
        if suivi:
            motif = 'recensement ciblé'
            for contexte, ligne in suivi['chevaux'].items():
                cle = associations.get(contexte, contexte)
                self.cibles.setdefault(cle, {
                    **chevaux.get(cle, {}), **ligne, 'engagement': contexte.rsplit('_', 1)[0]})
        elif rattrapage:
            motif = 'rattrapage global des historiques'
            self.cibles = {
                cle: horse.copy() for cle, horse in chevaux.items()
                if not horse.get('cible_equivalente_a')
                and (horse.get('sync') == 'A_FAIRE' or not horse.get('rattrapage_complet_au_utc')
                     or horse.get('ferrures_manquantes'))
            }
        else:
            motif = 'publication de captures Git' if phase == 'publication' else 'priorité aux échéances J/J+1'
            self.cibles = {cle: horse.copy() for cle, horse in chevaux.items()
                          if (horse.get('sync') == 'A_FAIRE'
                              or (phase != 'publication' and horse.get('vu_utc') == state.get('passage_utc')
                                  and (state.get('politique_collecte') != 'PROCHAINS_DEPARTS_SEULEMENT'
                                       or horse.get('depart_a_venir_utc'))))}
        self.positions = {key: i for i, key in enumerate(self.cibles, 1)}
        courses = {h['engagement'] for h in self.cibles.values() if h.get('engagement')}
        jours = sorted({code[:10] for code in courses})
        lieux = set()
        for jour in jours:
            programme = lire(cache/'sources_pmu'/f'programme_{jour}.json')
            for course in programme.get('programme', []) + programme.get('courses_jalons', []):
                if f"{jour}_{course['code']}" in courses and course.get('hippodrome'):
                    lieux.add(course['hippodrome'])
        dates = ', '.join(date.fromisoformat(jour).strftime('%d/%m/%Y') for jour in jours)
        if not rattrapage and any(jour < now.astimezone(PARIS).date().isoformat() for jour in jours):
            motif += ' · dates passées pour rattrapage ou republication'
        avant = Counter(h.get('collecte') for h in self.cibles.values() if h.get('statut') != 'NON_PARTANT')
        complets, partiels = avant['COMPLET'], avant['PARTIEL_HISTORIQUE']
        print(f"Geny | {afficher_instant(now)} | {self.declencheur} | {motif}", flush=True)
        print(f"Dates {dates or '—'} | {', '.join(sorted(lieux)) or (suivi or {}).get('hippodrome') or '—'} | "
              f"{len(courses)} courses | {len(self.cibles)} chevaux | {complets} complets · {partiels} partiels · "
              f"{sum(avant.values()) - complets - partiels} sans historique validé", flush=True)

    def renommer(self, contexte, ident):
        if contexte in self.positions and ident not in self.positions:
            self.positions[ident] = self.positions.pop(contexte)
            self.cibles[ident] = self.cibles.pop(contexte)

    def suivre(self, cle, horse, *, publication=False, echec_publication=False):
        if cle not in self.cibles or cle in self.traites:
            return
        self.traites.add(cle)
        cible = self.cibles[cle]
        course = (cible.get('engagement') or '').rsplit('_', 1)[-1] or '—'
        nombre = horse.get('nombre_performances_partielles') if horse.get('collecte') == 'PARTIEL_HISTORIQUE' else horse.get('nombre_performances')
        attendu = horse.get('nombre_annonce_geny', nombre if horse.get('collecte') == 'COMPLET' else None)
        compteur = f"{nombre}/{attendu if attendu is not None else '?'} performances" if nombre is not None else ''
        details = horse.get('sync_details', {}).get('Historique chevaux', {}) if publication else {}
        ajouts = details.get('lignes_ajoutees', 0)
        self.ajouts += ajouts
        self.cellules += details.get('cellules_actualisees', 0)
        self.ferrures += max(0, cible.get('ferrures_manquantes', 0) - horse.get('ferrures_manquantes', 0))
        cause = ''
        reprise = None
        if echec_publication:
            statut, cause = 'PUBLICATION EN ÉCHEC', horse.get('erreur')
            reprise = horse.get('prochaine_sync_utc')
        elif horse.get('sync') == 'A_FAIRE':
            statut, cause = 'PUBLICATION EN ATTENTE', 'Capture sauvegardée, relecture Sheets à effectuer'
            reprise = horse.get('prochaine_sync_utc')
        elif horse.get('collecte') == 'PARTIEL_HISTORIQUE':
            statut, cause = 'HISTORIQUE PARTIEL', ', '.join(horse.get('motifs_incompletude', []))
            reprise = horse.get('prochain_essai_utc')
        elif horse.get('collecte') == 'COMPLET':
            if nombre == 0:
                statut = 'IDENTIFIÉ SANS CARRIÈRE'
            elif horse.get('ferrures_manquantes'):
                statut, cause = 'FERRURES MANQUANTES', f"{horse['ferrures_manquantes']} à vérifier"
                reprise = horse.get('prochain_essai_utc')
            else:
                statut = 'DÉJÀ À JOUR' if cible.get('statut') == 'PUBLIE' and not ajouts else 'COMPLET'
        else:
            echec = horse.get('dernier_echec_collecte', {})
            verdict = echec.get('statut', '')
            if verdict in ('ACCES_REFUSE_403', 'ACCES_LIMITE_429'):
                statut = 'ACCÈS REFUSÉ'
            elif not (horse.get('id') or horse.get('geny')):
                statut = 'NON IDENTIFIÉ'
            else:
                statut = 'EXTRACTION EN ÉCHEC'
            diagnostic_tolerance = echec.get('diagnostic_tolerance_ecart')
            cause = ' · '.join(filter(None, (verdict, ', '.join(echec.get('motifs') or []),
                                              echec.get('erreur'),
                                              f'Tolérance : {diagnostic_tolerance}' if diagnostic_tolerance else '')))
            reprise = horse.get('prochain_essai_utc')
        motif_lecture = cible.get('motif_actualisation') if self.phase == 'acquisition' else None
        morceaux = [statut, compteur, f'Motif lecture : {motif_lecture}' if motif_lecture else '',
                    f'+{ajouts} ajout(s)' if ajouts else '',
                    'Publication OK' if publication and details.get('controle', {}).get('statut') == 'VALIDE' else '',
                    cause, f'Reprise {afficher_instant(self.instant(reprise))}' if self.instant(reprise) else '']
        ligne = f"[{self.positions[cle]}/{len(self.cibles)}] {course} | {cible.get('nom', '')} | " + ' | '.join(filter(None, morceaux))
        self.lignes[cle] = (statut, ligne)
        print(ligne, flush=True)

    def terminer(self, etat, *, fin, sheets, motif):
        if self.rattrapage:
            bilan = etat.get('bilan', {})
            cycle = etat.get('collecte_cycle', {})
            print(f"Bilan W03 | {len(self.traites)} chevaux traités | "
                  f"{bilan.get('captures_validees', 0)} carrières complètes, "
                  f"{bilan.get('captures_partielles', 0)} partielles | "
                  f"{cycle.get('chevaux_confirmes_sheets', 0)} publications vérifiées, "
                  f"{bilan.get('synchronisations_en_attente', 0)} en attente | "
                  f"{bilan.get('travaux_distincts_restants', 0)} dossiers distincts à reprendre | Fin {motif}",
                  flush=True)
        summary = os.getenv('GITHUB_STEP_SUMMARY')
        if not summary:
            return
        regroupement = defaultdict(Counter)
        for cle, cible in self.cibles.items():
            course = cible.get('engagement') or 'Sans course'
            statut = self.lignes.get(cle, ('',))[0]
            if not statut:
                if cible.get('statut') == 'NON_PARTANT':
                    statut = 'NON-PARTANT'
                elif cible.get('statut') == 'PUBLIE' or (
                        cible.get('collecte') == 'COMPLET' and not cible.get('motif_actualisation')
                        and cible.get('sync') != 'A_FAIRE'):
                    statut = 'DÉJÀ À JOUR'
                else:
                    statut = 'EN ATTENTE DE TRAITEMENT'
            regroupement[course][statut] += 1
        cumul = sum(regroupement.values(), Counter())
        cycle = etat.get('publication_cycle' if self.phase == 'publication' else 'collecte_cycle', {})
        collecte = {} if self.phase == 'publication' else etat.get('bilan', {})
        with open(summary, 'a', encoding='utf-8') as out:
            titre = 'Rattrapage global Geny' if self.rattrapage else 'Collecte Geny'
            print(f"\n### {titre} · {afficher_instant(self.debut)}\n", file=out)
            print(f"- {len(self.cibles)} ciblés, {len(self.traites)} traités, "
                  f"{cumul['EN ATTENTE DE TRAITEMENT']} restant à traiter. Fin `{motif}`.", file=out)
            print(f"- {collecte.get('captures_validees', 0)} captures complètes et "
                  f"{collecte.get('captures_partielles', 0)} partielles. "
                  f"{self.ajouts} performances ajoutées, {self.cellules} cellules corrigées, "
                  f"{self.ferrures} ferrures récupérées.", file=out)
            print(f"- {(cycle or {}).get('chevaux_confirmes_sheets', 0)} publications confirmées. "
                  f"{etat.get('bilan', {}).get('synchronisations_en_attente', 0)} captures en attente dans la file.", file=out)
            duree = (fin - self.debut).total_seconds()
            debit = 3600 * len(self.traites) / duree if duree else 0
            print(f"- Durée {duree:.0f} s, {debit:.1f} chevaux traités/h, "
                  f"{(cycle or {}).get('requetes_http_geny', 0)} requêtes Geny et "
                  f"{sheets[0]} lectures / {sheets[1]} écritures Sheets.", file=out)
            if self.rattrapage:
                print(f"- {collecte.get('travaux_distincts_restants', 0)} dossiers distincts à reprendre dans le lot.",
                      file=out)
            for course, compte in sorted(regroupement.items()) if not self.rattrapage else ():
                jour, _, code = course.partition('_')
                label = date.fromisoformat(jour).strftime('%d/%m/%Y') + ' ' + code if code else course
                print(f"- {label} · " + ', '.join(f"{n} {statut.lower()}" for statut, n in compte.items()), file=out)
            anomalies = [ligne for statut, ligne in self.lignes.values()
                         if statut not in ('COMPLET', 'DÉJÀ À JOUR', 'IDENTIFIÉ SANS CARRIÈRE')]
            if anomalies:
                print("\n**Anomalies examinées**\n", file=out)
                for ligne in anomalies:
                    print('- ' + ligne, file=out)
