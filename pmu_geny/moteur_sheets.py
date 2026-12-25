"""Moteur unique d'écriture Sheets, commun aux publications cheval et cycle."""
import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from contextlib import contextmanager
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

from dashboard.trot_analytics.dates import DATE_PATTERN, DATETIME_PATTERN, DISPLAY_PREFIX, cle_indicateur, date_kind, depuis_nombre, meme_date_sheets, vers_cellule_operationnelle, vers_nombre

from .controle_sync_sheets import HISTORY,lire_cles_independantes,verifier_avant,verifier_apres
from .lectures_sheets import get_lecture


class ErreurSynchronisation(RuntimeError):
    pass


class ErreurSheetsTemporaire(ErreurSynchronisation):
    def __init__(self, status, delay):
        super().__init__(f'Requete Sheets refusee, HTTP {status}')
        self.delay = delay


class SynchronisationOccupee(ErreurSynchronisation):
    pass


@contextmanager
def verrou_local(spreadsheet):
    # Les runners distincts sont sérialisés par pmu-donnees-production dans Actions.
    # Ce verrou supplémentaire protège les processus locaux visant le même fichier.
    directory=Path(os.getenv('PMU_SHEETS_LOCK_DIR',tempfile.gettempdir()))
    directory.mkdir(parents=True,exist_ok=True)
    name='pmu-sheets-'+hashlib.sha256(spreadsheet.encode()).hexdigest()[:24]+'.lock'
    with (directory/name).open('a') as handle:
        try:fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SynchronisationOccupee('Une synchronisation locale est déjà en cours') from exc
        try:yield
        finally:fcntl.flock(handle.fileno(),fcntl.LOCK_UN)


def ouvrir_session():
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession
    info=json.loads(os.environ['GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON'])
    return AuthorizedSession(Credentials.from_service_account_info(
        info,scopes=['https://www.googleapis.com/auth/spreadsheets']))


def regrouper_cellules(tab, updates):
    """Regrouper les cellules contiguës d'une colonne sans écrire dans les trous."""
    from .sync_google_sheets import colname
    result=[];previous_row=previous_col=None;block=None
    for row,col,value in sorted(updates,key=lambda x:(x[1],x[0])):
        if col==previous_col and row==previous_row+1 and len(block['values'])<2000:
            block['values'].append([value])
        else:
            block={'range':f"'{tab}'!{colname(col)}{row}",'values':[[value]]}
            result.append(block)
        previous_row,previous_col=row,col
    return result


def formats_dates(sheet_id, headers, only=None):
    requests = []
    from .dates_registre import SOURCES
    composite_labels = {DISPLAY_PREFIX + label for label in SOURCES.values()}
    for col, field in enumerate(headers):
        kind = ('DATE_TIME' if field.startswith(DISPLAY_PREFIX) and field not in composite_labels
                else date_kind(field))
        if kind is None or (only is not None and field not in only):
            continue
        pattern = DATE_PATTERN if kind == "DATE" else DATETIME_PATTERN
        requests.append({"repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 1,
                      "startColumnIndex": col, "endColumnIndex": col + 1},
            "cell": {"userEnteredFormat": {"numberFormat": {"type": kind, "pattern": pattern}}},
            "fields": "userEnteredFormat.numberFormat",
        }})
    return requests


class SessionMesuree:
    def __init__(self,session):
        self.raw=session;self.lectures=0;self.ecritures=0
    def get(self,*args,**kwargs):
        self.lectures+=1;return self.raw.get(*args,**kwargs)
    def post(self,*args,**kwargs):
        # Ne jamais réessayer aveuglément un append : la reprise relit les clés.
        self.ecritures+=1;return self.raw.post(*args,**kwargs)


class SynchroniseurSheets:
    def __init__(self,cache,spreadsheet,session=None):
        self.cache=Path(cache);self.spreadsheet=spreadsheet
        self.base=f'https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet}'
        self.session=SessionMesuree(session if session is not None else ouvrir_session())
        self.observations_verifiees = False

    def fermer(self):
        close=getattr(self.session.raw,'close',None)
        if close:close()

    @staticmethod
    def check(response):
        status = response.status_code
        if status in (429, 500, 502, 503, 504):
            delay = 10 if status == 429 else 2
            try:
                delay = max(delay, float(getattr(response, 'headers', {}).get('Retry-After', 0)))
            except (TypeError, ValueError):
                pass
            raise ErreurSheetsTemporaire(status, delay)
        if status != 200:
            raise ErreurSynchronisation(f'Requete Sheets refusee, HTTP {status}')
        return response.json()

    def metadata(self):
        doc=self.check(get_lecture(self.session,self.base,
            params={'fields':'sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)),conditionalFormats,basicFilter)'},timeout=30))
        return {x['properties']['title']: {**x['properties'], 'conditionalFormats': x.get('conditionalFormats', []), 'basicFilter': x.get('basicFilter')}
                for x in doc['sheets']}

    def source(self):
        from .sync_google_sheets import source_rows,limiter_cours_registre,RETIRED_SHEET_COLUMNS
        raw=limiter_cours_registre(source_rows(self.cache))
        return {tab:{key:{field:value for field,value in row.items()
                         if field not in RETIRED_SHEET_COLUMNS.get(tab,())}
                     for key,row in rows.items()} for tab,rows in raw.items()}

    def _formater_observations(self, tab, sheet_id, headers, groupe, *, appends=False):
        from .sync_google_sheets import colname

        positions = {headers.index(name): label for name, label in groupe.libelles.items()}
        ranges = [f"'{tab}'!{colname(i+1)}1:{colname(i+1)}2" for i in positions]
        champs = {'ranges': ranges, 'fields': (
            'sheets(data(startColumn,rowData(values(note,userEnteredValue,userEnteredFormat(textFormat(italic))))))'
        )}
        def relire():
            doc = self.check(get_lecture(self.session, self.base, params=champs, timeout=30))
            return {block['startColumn'] if 'startColumn' in block else 0:
                    [row.get('values', [{}])[0] if row.get('values') else {}
                     for row in block.get('rowData', [])]
                    for sheet in doc.get('sheets', []) for block in sheet.get('data', [])}

        def conforme(cells, label):
            return (len(cells) == 2 and cells[0].get('userEnteredValue', {}).get('stringValue') == label
                    and cells[0].get('note') == groupe.usage and all(
                        cell.get('userEnteredFormat', {}).get('textFormat', {}).get('italic', False) == groupe.italique
                        for cell in cells))

        observed = relire()
        requests = []
        for i, label in positions.items():
            if not appends and conforme(observed.get(i, []), label):
                continue
            column = {'sheetId': sheet_id, 'startColumnIndex': i, 'endColumnIndex': i + 1}
            format_cell = {'userEnteredFormat': {'textFormat': {'italic': groupe.italique}}}
            requests.extend([
                {'repeatCell': {'range': {**column, 'startRowIndex': 0, 'endRowIndex': 1},
                                'cell': {**format_cell, 'note': groupe.usage},
                                'fields': 'userEnteredFormat.textFormat.italic,note'}},
                {'repeatCell': {'range': {**column, 'startRowIndex': 1}, 'cell': format_cell,
                                'fields': 'userEnteredFormat.textFormat.italic'}},
            ])
        if requests:
            self.check(self.session.post(self.base+':batchUpdate', json={'requests': requests}, timeout=30))
            observed = relire()
        if not all(conforme(observed.get(i, []), label) for i, label in positions.items()):
            raise ErreurSynchronisation('En-têtes ou format des observations non confirmés dans Sheets')
        print(f'COLONNES_OBSERVATION_VERIFIEES={len(positions)} italique={groupe.italique}', flush=True)

    def _formater_profils(self, properties, headers):
        from dashboard.trot_analytics.profils import (
            CRACK_CONFIRME, HAUT_POTENTIEL, PALETTE, SEPARATEUR_PROFILS,
        )
        from .sync_google_sheets import colname

        colonnes = [headers.index(nom) for nom in ('cheval', 'profil_partant')]
        lignes = properties['gridProperties']['rowCount']
        plages = [{'sheetId': properties['sheetId'], 'startRowIndex': 1, 'endRowIndex': lignes,
                   'startColumnIndex': i, 'endColumnIndex': i + 1} for i in colonnes]
        anciennes = properties['conditionalFormats']
        prochain_index = len(anciennes)
        requetes = []
        ref = f'${colname(colonnes[1] + 1)}2'

        def rgb(couleur):
            return {canal: round(int(couleur[i:i+2], 16) / 255, 6)
                    for canal, i in zip(('red', 'green', 'blue'), (1, 3, 5))}

        def meme_format(actuel, attendu):
            # Sheets renvoie parfois les composantes RGB en simple précision.
            return actuel.get('textFormat', {}).get('bold') is True and all(
                abs(obtenu.get(canal, 0) - valeur) < 1e-6
                for obtenu, cible in (
                    (actuel.get('backgroundColorStyle', {}).get('rgbColor', {}),
                     attendu['backgroundColorStyle']['rgbColor']),
                    (actuel.get('textFormat', {}).get('foregroundColorStyle', {}).get('rgbColor', {}),
                     attendu['textFormat']['foregroundColorStyle']['rgbColor']),
                ) for canal, valeur in cible.items())

        for statut, (fond, texte, _) in PALETTE.items():
            if statut == CRACK_CONFIRME:
                cumul = SEPARATEUR_PROFILS + HAUT_POTENTIEL
                valeurs = (CRACK_CONFIRME, CRACK_CONFIRME + cumul, 'Crack', 'Crack' + cumul)
                formule = '=' + '+'.join(f'({ref}="{valeur}")' for valeur in valeurs) + '>0'
                ancienne_formule = f'={ref}="Crack"'
            else:
                formule = ancienne_formule = f'={ref}="{statut}"'
            condition = {'type': 'CUSTOM_FORMULA', 'values': [{'userEnteredValue': formule}]}
            format_cellule = {
                'backgroundColorStyle': {'rgbColor': rgb(fond)},
                'textFormat': {'bold': True, 'foregroundColorStyle': {'rgbColor': rgb(texte)}},
            }
            regle = {'ranges': plages, 'booleanRule': {'condition': condition, 'format': format_cellule}}
            index = next((i for i, ancienne in enumerate(anciennes)
                          if ancienne.get('booleanRule', {}).get('condition', {}).get('values')
                          in ([{'userEnteredValue': formule}], [{'userEnteredValue': ancienne_formule}])
                          and ancienne['booleanRule']['condition'].get('type') == 'CUSTOM_FORMULA'), None)
            if index is None:
                requetes.append({'addConditionalFormatRule': {'index': prochain_index, 'rule': regle}})
                prochain_index += 1
            elif (anciennes[index].get('ranges') != plages
                  or anciennes[index]['booleanRule']['condition'] != condition
                  or not meme_format(anciennes[index]['booleanRule'].get('format', {}), format_cellule)):
                requetes.append({'updateConditionalFormatRule': {
                    'sheetId': properties['sheetId'], 'index': index, 'rule': regle}})
        if requetes:
            self.check(self.session.post(self.base + ':batchUpdate',
                json={'requests': requetes}, timeout=30))

    def _correspondances_archivees(self, existing, incoming):
        from .historiques_incrementaux import course_geny_connue
        from .identites_chevaux import IndexGeny, TentativesGeny, champs_correspondance_geny
        from .liaison_chevaux_v22 import nom_normalise

        participants = [r for r in existing if r.get('course_key') and r.get('numero') and r.get('cheval')]
        cles = Counter((r['course_key'], str(r['numero'])) for r in participants)
        noms = Counter((r['course_key'], nom_normalise(r['cheval'])) for r in participants)
        archives = {}
        for row in participants:
            key, number = row['course_key'], str(row['numero'])
            cle = f'{key}|{number}'
            if cle in incoming or cles[key, number] != 1:
                continue
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}\|[^|]+\|R\d+C\d+', str(key)):
                continue
            archives[cle] = row
        if not archives:
            return {}
        index = IndexGeny(self.cache)
        tentatives = TentativesGeny(self.cache, datetime.now(timezone.utc))
        result = {}
        for cle, row in archives.items():
            date, _, code = row['course_key'].split('|')
            number, name = str(row['numero']), row['cheval']
            engagement = f'{date}_{code}'
            age = str(row.get('age_ans', ''))
            year = int(date[:4]) - int(age) if age.isdigit() else None
            cid = course_geny_connue(self.cache, engagement)
            link, methode = index.resoudre(name, cid, number, annee=year,
                                          nom_repris=noms[row['course_key'], nom_normalise(name)] > 1)
            tentative = tentatives.retrouver(engagement, number, name, None)
            result[cle] = {'course_key': row['course_key'], 'numero': number,
                           **champs_correspondance_geny(tentative, None, link.get('id'), methode)}
        return result

    def _controler_correspondances(self, tab, properties, headers, incoming, *, formater):
        from dashboard.trot_analytics.correspondance_geny import CHAMP, STATUTS
        from .sync_google_sheets import colname

        index = headers.index(CHAMP)
        col = colname(index + 1)
        sheet_id = properties['sheetId']
        plage = {'sheetId': sheet_id, 'startRowIndex': 1, 'startColumnIndex': index, 'endColumnIndex': index + 1}
        scope = f"'{tab}'!{col}2:{col}"
        # Relire les clés indépendamment pour associer chaque note à la bonne ligne.
        cles = []
        for field in ('course_key', 'numero'):
            c = colname(headers.index(field) + 1)
            cles.append(f"'{tab}'!{c}2:{c}")
        values = self.check(get_lecture(self.session, self.base + '/values:batchGet',
            params={'ranges': cles, 'valueRenderOption': 'UNFORMATTED_VALUE'}, timeout=30))
        keys, numbers = ([row[0] if row else '' for row in part.get('values', [])]
                         for part in values['valueRanges'])
        grid = self.check(get_lecture(self.session, self.base,
            params={'ranges': scope, 'fields': 'sheets(data(startRow,rowData(values(note,effectiveValue))))'},
            timeout=30))
        cells = (grid['sheets'][0].get('data') or [{}])[0].get('rowData', [])
        requests = []
        confirmed = set()
        for row, (key, number) in enumerate(zip(keys, numbers), start=2):
            row_key = f'{key}|{number}'
            expected = incoming.get(row_key)
            if not expected or row_key in confirmed:
                continue
            confirmed.add(row_key)
            cell = ((cells[row-2].get('values') or [{}])[0] if row-2 < len(cells) else {})
            if cell.get('effectiveValue', {}).get('stringValue') != expected[CHAMP]:
                raise ErreurSynchronisation('Correspondance Geny non confirmée dans Sheets : ' + row_key)
            note = expected.get('_note_correspondance_geny', '')
            if cell.get('note', '') != note:
                requests.append({'updateCells': {'start': {'sheetId': sheet_id, 'rowIndex': row-1,
                    'columnIndex': index}, 'rows': [{'values': [{'note': note}]}], 'fields': 'note'}})
        if confirmed != incoming.keys():
            raise ErreurSynchronisation('Correspondances Geny absentes après publication')
        if formater:
            anciennes = properties['conditionalFormats']
            for code, (_, fond) in STATUTS.items():
                condition = {'type': 'TEXT_EQ', 'values': [{'userEnteredValue': code}]}
                rgb = {canal: int(fond[i:i+2], 16)/255 for canal, i in zip(('red','green','blue'), (1,3,5))}
                existing = next((i for i, rule in enumerate(anciennes)
                    if rule.get('booleanRule', {}).get('condition') == condition
                    and rule.get('ranges', [{}])[0].get('startColumnIndex') == index), None)
                if existing is None:
                    requests.append({'addConditionalFormatRule': {'index': len(anciennes),
                        'rule': {'ranges': [plage], 'booleanRule': {'condition': condition,
                            'format': {'backgroundColorStyle': {'rgbColor': rgb}}}}}})
            filtre = properties.get('basicFilter')
            if filtre and filtre.get('range', {}).get('endColumnIndex', len(headers)) < len(headers):
                requests.append({'setBasicFilter': {'filter': {**filtre, 'range': {
                    **filtre['range'], 'endColumnIndex': len(headers)}}}})
            elif not filtre:
                requests.append({'setBasicFilter': {'filter': {'range': {'sheetId': sheet_id,
                    'startRowIndex': 0, 'startColumnIndex': 0, 'endColumnIndex': len(headers)}}}})
        for start in range(0, len(requests), 250):
            self.check(self.session.post(self.base+':batchUpdate',
                json={'requests': requests[start:start+250]}, timeout=30))
        return len(confirmed)

    def _synchroniser_onglet(self,tab,incoming,properties,*,full_source,allow_structure,
                             reconciliation=None, lot=False):
        from .sync_google_sheets import AVIS_GENY_COLUMNS,lire_feuille_complete,canonical_headers,plan_sheet,colname,DISPLAY_NAMES,reconcilier_cles_historiques,RETIRED_SHEET_COLUMNS,SHEET_HEADER_LABELS
        values=lire_feuille_complete(self.session,self.base,tab,properties,raw_dates=True)
        if not values:raise ErreurSynchronisation('Onglet sans en-tetes : '+tab)
        if allow_structure:
            removed=[i for i,name in enumerate(canonical_headers(values[0])) if name in RETIRED_SHEET_COLUMNS.get(tab,())]
            if removed:
                self.check(self.session.post(self.base+':batchUpdate',json={'requests':[
                    {'deleteDimension':{'range':{'sheetId':properties['sheetId'],'dimension':'COLUMNS',
                                               'startIndex':i,'endIndex':i+1}}}
                    for i in reversed(removed)]},timeout=30))
                properties=self.metadata()[tab]
                values=lire_feuille_complete(self.session,self.base,tab,properties,raw_dates=True)
                if not values:raise ErreurSynchronisation('En-tetes absents apres retrait des colonnes')
            labels=SHEET_HEADER_LABELS.get(tab,{})
            replacements=[{'range':f"'{tab}'!{colname(i+1)}1",'values':[[labels[name]]]} for i,name in
                          enumerate(canonical_headers(values[0])) if name in labels and values[0][i]!=labels[name]]
            if replacements:
                self.check(self.session.post(self.base+'/values:batchUpdate',
                    json={'valueInputOption':'RAW','data':replacements},timeout=30))
                values=lire_feuille_complete(self.session,self.base,tab,properties,raw_dates=True)
        headers=canonical_headers(values[0])
        existing=[{name: depuis_nombre(name, value) for name, value in zip(headers, row)}
                  for row in values[1:]]
        from dashboard.trot_analytics.correspondance_geny import CHAMP
        if tab != HISTORY:
            from .sync_google_sheets import stabiliser_cles_courses
            incoming = stabiliser_cles_courses(existing, incoming, participations=tab == 'Courses & Prévisions')
        avis = {key: row for key, row in incoming.items()
                if tab == 'Courses & Prévisions' and any(row.get(champ) for champ in AVIS_GENY_COLUMNS)}
        avis_attendus = {}
        if avis and not allow_structure:
            from .liaison_chevaux_v22 import nom_normalise
            cles = Counter(f"{row.get('course_key')}|{row.get('numero')}" for row in existing)
            for index, row in enumerate(existing, start=2):
                cle = f"{row.get('course_key')}|{row.get('numero')}"
                attendu = avis.get(cle)
                if (attendu and cles[cle] == 1
                        and row.get('non_partant') != 'NON_PARTANT'
                        and (nom := nom_normalise(row.get('cheval')))
                        and nom == nom_normalise(attendu.get('cheval'))):
                    avis_attendus[index] = attendu
            avis_acceptes = {f"{row['course_key']}|{row['numero']}" for row in avis_attendus.values()}
            for cle in avis.keys() - avis_acceptes:
                # La publication d'avis seule ne crée aucune ligne manquante.
                incoming.pop(cle)
            if avis_attendus and not set(AVIS_GENY_COLUMNS) <= set(headers):
                raise ErreurSynchronisation('Colonnes des avis Geny absentes du registre Sheets')
        statut_seul = tab == 'Courses & Prévisions' and not allow_structure and any(CHAMP in row for row in incoming.values())
        if statut_seul or (tab == 'Courses & Prévisions' and reconciliation is not None and not allow_structure):
            deja_publies = {f"{row.get('course_key')}|{row.get('numero')}" for row in existing}
            incoming = {key: row for key, row in incoming.items() if key in deja_publies}
        diagnostics, anomalies = {}, {}
        if tab == 'Courses & Prévisions' and reconciliation is not None:
            from .reconciliation_historiques import CHAMPS_HISTORIQUE, ReconciliationHistoriques
            reconciliation_moteur = ReconciliationHistoriques(self.cache, reconciliation['historique'])
            diagnostics, anomalies = reconciliation_moteur.participations(existing, incoming)
            if reconciliation.get('reprises'):
                reconciliation['publications_a_reprendre'] = reconciliation_moteur.publications_a_reprendre()
            # Seule la projection courante possède ces champs de restitution.
            legacy = CHAMPS_HISTORIQUE | {CHAMP, '_note_correspondance_geny'}
            incoming = {key: {field: value for field, value in row.items() if field not in legacy}
                        for key, row in incoming.items()}
            for key, diagnostic in diagnostics.items():
                incoming[key] = {**incoming.get(key, {}), **diagnostic}
            statut_seul = statut_seul or bool(diagnostics and not allow_structure)
        elif statut_seul:
            incoming = {**incoming, **self._correspondances_archivees(existing, incoming)}
        if tab==HISTORY:
            incoming=reconcilier_cles_historiques(existing,incoming)
        all_headers,updates,appends=plan_sheet(headers,existing,incoming,tab)
        effective_headers = all_headers if allow_structure else headers
        if not allow_structure and tab == HISTORY and any(row.get('cle_sortie_pmu') for row in incoming.values()):
            from .sorties_pmu import COLONNES
            effective_headers = [field for field in all_headers if field in headers or field in COLONNES]
        if statut_seul and CHAMP not in headers:
            effective_headers = [*headers, CHAMP]
        if not allow_structure:
            allowed = {i for i, field in enumerate(all_headers, 1) if field in effective_headers}
            updates = [(r, effective_headers.index(all_headers[c-1])+1, v) for r, c, v in updates if c in allowed]
            appends = [[row[all_headers.index(field)] for field in effective_headers] for row in appends]
        control=None
        if tab==HISTORY:
            independent=lire_cles_independantes(self.session,self.base,tab,properties,headers)
            control=verifier_avant(effective_headers,existing,incoming,appends,
                                  full_source=full_source,observed_keys=independent)
        extra=effective_headers[len(headers):]
        width=properties['gridProperties']['columnCount']
        structure = []
        if len(effective_headers)>width:
            structure.append({'appendDimension':{'sheetId':properties['sheetId'],'dimension':'COLUMNS',
                                                 'length':len(effective_headers)-width}})
        exemplars = {
            'gagnant_direct_selection': 'top3_direct_top3',
            'gagnant_ml_selection': 'ml_top3',
            **{f'gagnant_{mode}_{field}': reference
               for mode in ('direct', 'ml')
               for field, reference in (
                   ('numero', f'top3_{mode}_numeros'), ('nom', f'top3_{mode}_noms'),
                   ('rang', f'score_{mode}'), ('verdict', f'score_{mode}'))},
        }
        sheet_id = properties['sheetId']
        for index, name in enumerate(extra, start=len(headers)):
            reference = exemplars.get(name)
            if reference not in headers:
                continue
            source = headers.index(reference)
            structure.extend([
                {'copyPaste': {
                    'source': {'sheetId':sheet_id,'startColumnIndex':source,'endColumnIndex':source+1},
                    'destination': {'sheetId':sheet_id,'startColumnIndex':index,'endColumnIndex':index+1},
                    'pasteType': 'PASTE_FORMAT',
                }},
                {'updateDimensionProperties': {
                    'range': {'sheetId':sheet_id,'dimension':'COLUMNS','startIndex':index,'endIndex':index+1},
                    'properties': {'pixelSize':205 if name.endswith('_nom') else 175},
                    'fields': 'pixelSize',
                }},
            ])
        legacy_history = tab == HISTORY and not any(field.startswith(DISPLAY_PREFIX)
                                                    for field in effective_headers)
        encoder = vers_nombre if legacy_history else vers_cellule_operationnelle
        staged = {(row, col): encoder(effective_headers[col - 1], value)
                  for row, col, value in updates}
        if allow_structure:
            for row_number, raw in enumerate(values[1:], start=2):
                for col, (field, value) in enumerate(zip(headers, raw), start=1):
                    if not legacy_history and date_kind(field) == "DATE_TIME":
                        continue  # La représentation d'un instant existant ne motive aucune réécriture.
                    converted = encoder(field, value)
                    if converted != value:
                        staged.setdefault((row_number, col), converted)
        updates = [(row, col, value) for (row, col), value in staged.items()]
        appends = [[encoder(field, value) for field, value in zip(effective_headers, row)]
                   for row in appends]
        from .dates_registre import enrichir_publication
        updates = enrichir_publication(tab, effective_headers, updates, appends)
        changed_dates = {field for field in extra if date_kind(field)}
        changed_dates.update(effective_headers[col - 1] for _, col, _ in updates
                             if date_kind(effective_headers[col - 1]))
        if appends:
            changed_dates.update(field for field in effective_headers
                                 if date_kind(field) or field.startswith(DISPLAY_PREFIX))
        if changed_dates:
            only = changed_dates if changed_dates == {'ipr_calcul_utc'} else None
            structure.extend(formats_dates(sheet_id, effective_headers, only))
        if structure:
            self.check(self.session.post(self.base+':batchUpdate',json={'requests':structure},timeout=30))
        cells=[]
        if extra:cells.append({'range':f"'{tab}'!{colname(len(headers)+1)}1:{colname(len(effective_headers))}1",
                               'values':[[DISPLAY_NAMES.get(k,k) for k in extra]]})
        if any(field.startswith(DISPLAY_PREFIX) for field in effective_headers):
            # Une date technique et son affichage sont écrits dans le même lot.
            by_row_block = {}
            for update in updates:
                by_row_block.setdefault((update[0] - 2) // 200, []).append(update)
            batches = ([cells] if cells else []) + [
                regrouper_cellules(tab, block) for block in by_row_block.values()
            ]
        else:
            cells.extend(regrouper_cellules(tab, updates))
            batches = [cells[start:start + 350] for start in range(0, len(cells), 350)]
        for batch in batches:
            self.check(self.session.post(self.base+'/values:batchUpdate',
                json={'valueInputOption':'RAW','data':batch},timeout=45))
        if appends and tab == 'Courses & Prévisions':
            # Éviter la détection implicite de table de values:append, qui peut
            # insérer le lot devant l'en-tête du registre.
            def cellule(value):
                if value == '':
                    return {}
                kind = 'numberValue' if type(value) in (int, float) else 'stringValue'
                return {'userEnteredValue': {kind: value}}

            self.check(self.session.post(self.base+':batchUpdate', json={'requests': [{'appendCells': {
                'sheetId': sheet_id, 'fields': 'userEnteredValue',
                'rows': [{'values': [cellule(value) for value in row]} for row in appends],
            }}]}, timeout=45))
        elif appends:
            path=quote("'"+tab+"'!A1",safe="!:'")
            self.check(self.session.post(self.base+'/values/'+path+':append',
                params={'valueInputOption':'RAW','insertDataOption':'INSERT_ROWS'},
                json={'values':appends},timeout=45))
        if tab == 'Courses & Prévisions' and allow_structure and {'cheval', 'profil_partant'} <= set(effective_headers):
            self._formater_profils(self.metadata()[tab] if appends else properties, effective_headers)
        if tab == 'Courses & Prévisions' and allow_structure:
            from .ipr import actif
            from dashboard.trot_analytics.usages import IPR
            if actif():
                self.observations_verifiees = False
                try:
                    self._formater_observations(tab, sheet_id, effective_headers, IPR, appends=bool(appends))
                    self.observations_verifiees = True
                except Exception as exc:
                    print(f'::warning::Format IPR non certifié ({type(exc).__name__})', flush=True)
        if tab == 'Courses & Prévisions' and allow_structure:
            from dashboard.trot_analytics.usages import EXPERIMENTAL, Groupe
            from .avis_zeturf import LIBELLES
            if LIBELLES.keys() <= set(effective_headers):
                try:
                    self._formater_observations(tab, sheet_id, effective_headers,
                                                Groupe(LIBELLES, EXPERIMENTAL), appends=bool(appends))
                except Exception as exc:
                    print(f'::warning::Format ZEturf non certifié ({type(exc).__name__})', flush=True)
        if tab == HISTORY and appends:
            from dashboard.trot_analytics.usages import GENY_HISTORIQUE
            if GENY_HISTORIQUE.libelles.keys() <= set(effective_headers):
                self._formater_observations(tab, sheet_id, effective_headers, GENY_HISTORIQUE, appends=True)
        result={'lignes_ajoutees':len(appends),'cellules_actualisees':len(updates),'lignes_source':len(incoming)}
        if avis and not allow_structure:
            result['avis_geny'] = {
                'partants_relus': self._relire_avis_geny(tab, headers, avis_attendus),
                'partants_en_attente': len(avis) - len(avis_attendus),
            }
        correspondances = {key: row for key, row in incoming.items() if CHAMP in row}
        if tab == 'Courses & Prévisions' and CHAMP in effective_headers and correspondances:
            formater = allow_structure or CHAMP in extra
            result['correspondances_geny_verifiees'] = self._controler_correspondances(
                tab, self.metadata()[tab] if formater else properties, effective_headers,
                correspondances, formater=formater)
        if reconciliation is not None and tab == 'Courses & Prévisions' and not diagnostics:
            reconciliation['courses'] = existing
        if diagnostics:
            # Confirmer les trois champs courants sur les lignes réellement écrites.
            changed = (bool(appends) or any(effective_headers[col - 1] in CHAMPS_HISTORIQUE
                                            for _, col, _ in updates))
            after = self.lire_courses(self.metadata()) if changed else existing
            confirmed = {f"{r.get('course_key')}|{r.get('numero')}": r for r in after}
            for key, expected in diagnostics.items():
                actual = confirmed.get(key, {})
                for field in CHAMPS_HISTORIQUE.intersection(effective_headers):
                    target = expected[field]
                    value = actual.get(field)
                    if field == 'historique_maj_utc':
                        equal = meme_date_sheets(field, value or '', target)
                    else:
                        equal = str(value or '0') == str(target)
                    if not equal:
                        raise ErreurSynchronisation(f'Historique courant différent dans Sheets : {key}, {field}')
            reconciliation['courses'] = after
            result['reconciliation_historiques'] = {
                'participations_verifiees': len(diagnostics),
                'ecarts_avant': dict(anomalies),
                'etats': dict(Counter(row['historique_statut'] for row in diagnostics.values())),
            }
            print('RECONCILIATION_HISTORIQUES ' + json.dumps(result['reconciliation_historiques']), flush=True)
        if control:
            if batches or appends:
                fresh=self.metadata()[tab]
                after=lire_feuille_complete(self.session,self.base,tab,fresh,raw_dates=lot)
                if not after or canonical_headers(after[0])!=effective_headers:
                    raise ErreurSynchronisation('En-tetes modifies pendant la synchronisation')
                after_rows=[dict(zip(effective_headers,row)) for row in after[1:]]
            else:after_rows=existing
            result['controle']=verifier_apres(control,after_rows)
            if lot:
                id_col = effective_headers.index('identifiant_cheval')
                result['ajouts_par_cheval'] = dict(Counter(str(row[id_col]) for row in appends))
                result['updates_par_cheval'] = dict(Counter(
                    str(existing[row - 2].get('identifiant_cheval')) for row, _, _ in updates))
                # Contrôler chaque cellule du lot écrite après le contrôle global des clés.
                attendues = [(after_rows[row - 2], effective_headers[col - 1], expected)
                             for row, col, expected in updates]
                key_col = effective_headers.index('cle_performance')
                relues = {row['cle_performance']: row for row in after_rows if row.get('cle_performance')}
                for append in appends:
                    actual = relues[append[key_col]]
                    attendues.extend((actual, field, expected) for field, expected in zip(effective_headers, append))
                for actual, field, expected in attendues:
                    observed = actual.get(field, '')
                    equal = (meme_date_sheets(field, observed, expected) if date_kind(field)
                             else str(observed) == str(expected))
                    if not equal:
                        raise ErreurSynchronisation(
                            f"Cellule historique non confirmée ({actual.get('cle_performance')}, {field})")
            if reconciliation is not None:
                reconciliation['historique'] = [
                    {name: depuis_nombre(name, value) for name, value in row.items()} for row in after_rows
                ]
        if tab == HISTORY and control:
            # Réutiliser la relecture déjà faite, y compris les publications hors lot.
            from .sorties_pmu import confirmer_lectures_sheets
            confirmer_lectures_sheets(self.cache, incoming.values(), after_rows)
        print(f'SYNC_GOOGLE_SHEETS onglet={tab} lignes_source={len(incoming)} '
              f'cellules_mises_a_jour={len(updates)} lignes_ajoutees={len(appends)}',flush=True)
        return result

    def migrer_structure_geny(self, sauvegarde, *, appliquer=False):
        """Sauvegarder ou appliquer le même instantané sous le verrou du registre."""
        from .migration_geny import plages_migration, planifier, verifier
        from .structure_geny import couverture
        from .sync_google_sheets import canonical_headers, colname, lire_feuille_complete, reconcilier_cles_historiques
        from dashboard.trot_analytics.usages import GENY_HISTORIQUE

        with verrou_local(self.spreadsheet):
            props = self.metadata()[HISTORY]
            raw = lire_feuille_complete(self.session, self.base, HISTORY, props, raw_dates=True, render_option='FORMULA')
            if not raw:
                raise ErreurSynchronisation('Historique vide')
            headers = canonical_headers(raw[0])
            if any(len(row) > len(headers) for row in raw[1:]):
                raise ErreurSynchronisation('Données présentes au-delà des en-têtes historiques')
            rows = [dict(zip(headers, row)) for row in raw[1:]]
            independent = lire_cles_independantes(self.session, self.base, HISTORY, props, headers)
            keys = [str(row.get('cle_performance', '')).strip() for row in rows]
            if independent != Counter(filter(None, keys)):
                raise ErreurSynchronisation('Inventaire indépendant des clés incohérent')
            normalized = [{field: depuis_nombre(field, value) for field, value in row.items()} for row in rows]
            archives = reconcilier_cles_historiques(normalized, self.source()[HISTORY])
            columns, updates, conflicts, duplicates = planifier(headers, rows, archives)
            sauvegarde(raw)

            def couverture_par_hippodrome(lignes):
                hippodromes = defaultdict(list)
                for ligne in lignes:
                    lieu = str(ligne.get('hippodrome') or '').strip().casefold()
                    if any(nom in lieu for nom in ('vincennes', 'enghien', 'nantes', 'marseille')):
                        hippodromes[lieu].append(ligne)
                return {**couverture(lignes), 'hippodromes': {
                    nom: couverture(lignes) for nom, lignes in sorted(hippodromes.items())}}

            summary = {'lignes': len(rows), 'doublons': duplicates, 'conflits': conflicts,
                       'cellules_planifiees': len(updates), 'colonnes_ajoutees': len(columns) - len(headers),
                       'couverture_avant': couverture_par_hippodrome(rows),
                       'ajouts_par_champ': dict(Counter(columns[col - 1] for _, col, _ in updates))}
            if not appliquer:
                return summary
            sheet_id = props['sheetId']
            width = props['gridProperties']['columnCount']
            if len(columns) > width:
                self.check(self.session.post(self.base + ':batchUpdate', json={'requests': [
                    {'appendDimension': {'sheetId': sheet_id, 'dimension': 'COLUMNS',
                                         'length': len(columns) - width}},
                ]}, timeout=30))
            visible = raw[0] + [GENY_HISTORIQUE.libelles[field] for field in columns[len(headers):]]
            cells = plages_migration(HISTORY, updates)
            if columns != headers:
                cells.insert(0, {'range': f"'{HISTORY}'!{colname(len(headers) + 1)}1:{colname(len(columns))}1",
                                 'values': [visible[len(headers):]]})
            for start in range(0, len(cells), 8):
                payload = {'valueInputOption': 'RAW', 'data': cells[start:start + 8]}
                response = self.session.post(self.base + '/values:batchUpdate', json=payload, timeout=90)
                if response.status_code == 429:
                    time.sleep(60)
                    response = self.session.post(self.base + '/values:batchUpdate', json=payload, timeout=90)
                self.check(response)
            if cells:
                self._formater_observations(HISTORY, sheet_id, columns, GENY_HISTORIQUE)
            fresh = self.metadata()[HISTORY]
            after = lire_feuille_complete(self.session, self.base, HISTORY, fresh, raw_dates=True, render_option='FORMULA')
            verifier(raw, after, headers, visible, updates)
            after_keys = lire_cles_independantes(self.session, self.base, HISTORY, fresh, columns)
            if independent != after_keys:
                raise ErreurSynchronisation('Clés historiques modifiées')
            after_rows = [dict(zip(columns, row)) for row in after[1:]]
            summary['couverture_apres'] = couverture_par_hippodrome(after_rows)
            summary['cellules_restantes'] = len(planifier(columns, after_rows, archives)[1])
            if summary['cellules_restantes']:
                raise ErreurSynchronisation('Migration Geny non idempotente')
            return summary

    def lire_courses(self, tables):
        from .sync_google_sheets import canonical_headers, lire_feuille_complete
        tab = 'Courses & Prévisions'
        if tab not in tables:
            raise ErreurSynchronisation('Onglet absent : ' + tab)
        values = lire_feuille_complete(self.session, self.base, tab, tables[tab])
        if not values:
            raise ErreurSynchronisation('Onglet sans en-têtes : ' + tab)
        headers = canonical_headers(values[0])
        return [dict(zip(headers, row)) for row in values[1:] if row]

    def _relire_avis_geny(self, tab, headers, attendus):
        from .liaison_chevaux_v22 import nom_normalise
        from .publier_avis_geny import lire_plages
        from .sync_google_sheets import AVIS_GENY_COLUMNS, colname

        if not attendus:
            return 0
        champs = ('course_key', 'numero', 'cheval', *AVIS_GENY_COLUMNS)
        indices = sorted(attendus)
        for debut in range(indices[0], indices[-1] + 1, 1000):
            blocs = {i: attendus[i] for i in indices if debut <= i < debut + 1000}
            if not blocs:
                continue
            fin = max(blocs)
            colonnes = [colname(headers.index(champ) + 1) for champ in champs]
            plages = [f"'{tab}'!{col}{debut}:{col}{fin}" for col in colonnes]
            valeurs = dict(zip(champs, lire_plages(self, plages)))
            for index, row in blocs.items():
                position = index - debut
                for champ, colonne in valeurs.items():
                    if not row.get(champ):
                        continue
                    lu = colonne[position][0] if position < len(colonne) and colonne[position] else ''
                    if champ == 'cheval':
                        lu = nom_normalise(lu)
                        attendu = nom_normalise(row[champ])
                    else:
                        attendu = str(row[champ])
                    if str(lu) != attendu:
                        raise ErreurSynchronisation(f'Avis Geny non confirmé dans Sheets : {row["course_key"]}, {row["numero"]}, {champ}')
        return len(attendus)

    def _synchroniser_kpi(self,tables,source,*,relire_courses=False,courses_verifiees=None,verifier_cotes=False):
        from .kpi_registre import (
            INDICATEURS_RESULTATS, KPI_TAB, PUBLISHED_PREFIXES, calculer_kpi, plan_kpi, totaux_reference,
        )
        if KPI_TAB not in tables:
            raise ErreurSynchronisation('Onglet absent : ' + KPI_TAB)
        from dashboard.trot_analytics.quality_schema import HEADERS, SOURCE_HEADERS
        from .sync_google_sheets import colname
        width = tables[KPI_TAB]['gridProperties']['columnCount']
        path=quote(f"'{KPI_TAB}'!A:{colname(width)}",safe="!:'")
        values=self.check(get_lecture(self.session,self.base+'/values/'+path,
            params={'valueRenderOption':'UNFORMATTED_VALUE'},timeout=30)).get('values',[])
        sheets_courses = self.lire_courses(tables) if relire_courses else courses_verifiees
        if relire_courses or verifier_cotes:
            from .sync_google_sheets import COTES_COLUMNS, sheet_value
            published = {(row.get('course_key'), str(row.get('numero'))): row for row in sheets_courses}
            verified = set()
            ecarts = []
            for row in source['Courses & Prévisions'].values():
                if 'cote_releve_utc' not in row:
                    continue
                key = (row['course_key'], str(row['numero']))
                actual = published.get(key, {})
                champ = next((field for field in COTES_COLUMNS if field in row and not meme_date_sheets(
                    field, sheet_value(field, row[field]), sheet_value(field, actual.get(field)))), None)
                if champ:
                    message = f'Cote Sheets différente du collecteur : {key}, {champ}'
                    if verifier_cotes:
                        raise ErreurSynchronisation(message)
                    ecarts.append(message)
                elif row['cote_releve_utc']:
                    verified.add(key)
            if ecarts:
                print(f'::warning title=Contrôle des cotes::{len(ecarts)} partants en écart. '
                      f'Premier écart : {ecarts[0]}. KPI calculés sur le registre relu.', flush=True)
            print(f'COTES_SHEETS_VERIFIEES {len(verified)} cotes sur '
                  f'{len({key for key, _ in verified})} courses', flush=True)
        if values and values[0][:len(SOURCE_HEADERS)] == SOURCE_HEADERS:
            migration = values[0] != HEADERS
            if migration and (values[0] != SOURCE_HEADERS or 'Sauvegarde KPI avant refonte' in tables):
                raise ErreurSynchronisation('Schéma ou sauvegarde KPI inattendus')
            return self._publier_tableau_qualite(tables, source, values, path, sheets_courses, migration=migration)
        metrics = calculer_kpi(self.cache, source, sheets_courses=sheets_courses)
        from .dates_registre import nombre_kpi
        from .migration_dates_sheets import format_cell
        dates = {key: value for key, (value, *_) in metrics.items() if nombre_kpi(value, key) != value}
        metrics = {key: (nombre_kpi(value, key), definition, *total)
                   for key, (value, definition, *total) in metrics.items()}
        updates=plan_kpi(values,metrics)
        if updates:
            properties = tables[KPI_TAB]
            row_count = properties['gridProperties']['rowCount']
            last_row = max(int(re.search(r'\d+$', entry['range'])[0]) for entry in updates)
            structure = []
            if last_row > row_count:
                structure.append({'appendDimension': {'sheetId': properties['sheetId'], 'dimension': 'ROWS',
                                                      'length': last_row-row_count}})
            for entry in updates:
                cell = re.search(r'!([AC])(\d+)', entry['range'])
                if not cell:
                    continue
                first, row = cell[1], int(cell[2])
                label = (entry['values'][0][1] if first == 'A' else
                         values[row - 1][1] if first == 'C' else '')
                label = cle_indicateur(label)
                if label in dates:
                    structure.append(format_cell(properties['sheetId'], row, 2, 'DATE_TIME',
                                                 note=f'Affichage Europe/Paris. Source : {dates[label]}'))
            if structure:
                self.check(self.session.post(self.base+':batchUpdate',
                    json={'requests': structure}, timeout=30))
            self.check(self.session.post(self.base+'/values:batchUpdate',
                json={'valueInputOption':'RAW','data':updates},timeout=45))
        totals = totaux_reference(metrics)
        managed = {key: (value, definition, totals.get(key, '')) for key, (value, definition, *_) in metrics.items()
                   if key.startswith(PUBLISHED_PREFIXES) or (
                       key in INDICATEURS_RESULTATS and any(len(row) > 1 and cle_indicateur(row[1]) == key for row in values))}
        if managed:
            if updates:
                values = self.check(get_lecture(self.session, self.base+'/values/'+path,
                    params={'valueRenderOption':'UNFORMATTED_VALUE'}, timeout=30)).get('values', [])
            seen = set()
            for row in values[1:]:
                if len(row) < 2 or (key := cle_indicateur(row[1])) not in managed:
                    continue
                if key in seen:
                    raise ErreurSynchronisation('Indicateur KPI en double : ' + key)
                seen.add(key)
                for index, expected in enumerate(managed[key], 2):
                    if index == 4 and key not in totals:
                        continue
                    actual = row[index] if index < len(row) else ''
                    if actual != expected and not (
                            isinstance(expected, (float, int)) and isinstance(actual, (float, int))
                            and abs(expected - actual) <= (1e-10 if key in dates and index == 2 else 1e-12)):
                        raise ErreurSynchronisation('Vérification Sheets KPI échouée : ' + key)
            if seen != managed.keys():
                raise ErreurSynchronisation('Indicateurs KPI absents après synchronisation')
            identity = {key: managed[key][0] for key in sorted(seen)
                        if key.startswith(('Rattrapage · Chevaux ', 'Rattrapage · Contextes '))}
            if identity:
                print('KPI_IDENTIFICATION_GENY_VERIFIES ' + json.dumps(identity, ensure_ascii=False), flush=True)
            print(f'KPI_MATURITE_ML_VERIFIES={sum(k.startswith("Maturité ML · ") for k in seen)}',
                  f'KPI_SHEETS_VERIFIES={len(seen)}', flush=True)
        if relire_courses:
            print('KPI_COHORTES_SHEETS ' + json.dumps({
                key: value for key, (value, *_) in metrics.items()
                if key.startswith(('J · ', 'J+1 · '))},
                ensure_ascii=False), flush=True)
        print(f'SYNC_GOOGLE_SHEETS onglet={KPI_TAB} indicateurs_actualises={len(updates)}',flush=True)
        if os.getenv('PMU_KPI_HISTORY')=='true':
            from .historique_kpi import enregistrer
            enregistrer(self,tables,source=values)
        return {KPI_TAB:{'indicateurs_actualises':len(updates), 'indicateurs_verifies':len(managed)}}

    def _publier_tableau_qualite(self, tables, source, values, path, sheets_courses, *, migration):
        from .historique_kpi import TAB, enregistrer, lire_grille
        from .kpi_registre import KPI_TAB
        from .tableau_qualite import grille_lue, meme_grille, remplacement, tableau
        from .sync_google_sheets import canonical_headers, colname, lire_feuille_complete

        now = datetime.now(timezone.utc)
        previous = lire_grille(self, tables) if TAB in tables else []
        resultats = 'Résultats & Analyse'
        sheets_results = None
        lecture_echouee = False
        if resultats in tables and sheets_courses is not None:
            from requests.exceptions import RequestException

            try:
                grille = lire_feuille_complete(self.session, self.base, resultats, tables[resultats])
                headers = canonical_headers(grille[0]) if grille else []
                if not {'course_key', 'arrivee_officielle_numeros', 'statut_evaluation'} <= set(headers):
                    raise ValueError('En-têtes résultats incomplets')
                sheets_results = [dict(zip(headers, row)) for row in grille[1:] if row]
            except (ErreurSynchronisation, RequestException, OSError, ValueError) as exc:
                lecture_echouee = True
                print(f'::warning::KPI vainqueur : résultats Sheets indisponibles ({type(exc).__name__})', flush=True)
        desired = tableau(self.cache, source, now, previous, sheets_courses=sheets_courses,
                          sheets_results=sheets_results)
        if lecture_echouee:
            anciens = {row[1]: row for row in grille_lue(values) if len(row) > 1}
            desired = [anciens.get(row[1], row) if ' · Vainqueur ' in row[1] else row for row in desired]
        changed = not meme_grille(values, desired)
        if changed:
            props = tables[KPI_TAB]
            backup_id = max(prop['sheetId'] for prop in tables.values()) + 1 if migration else None
            self.check(self.session.post(self.base + ':batchUpdate',
                json={'requests': remplacement(props, desired, backup_id=backup_id)}, timeout=45))
            width = max(props['gridProperties']['columnCount'], len(desired[0]))
            path = quote(f"'{KPI_TAB}'!A:{colname(width)}", safe="!:'")
            actual = self.check(get_lecture(self.session, self.base+'/values/'+path,
                params={'valueRenderOption':'UNFORMATTED_VALUE'}, timeout=30)).get('values', [])
            if not meme_grille(actual, desired):
                raise ErreurSynchronisation('Vérification du nouveau tableau KPI échouée')
        # Un relevé journalier réutilise la même lecture que les deltas.
        if TAB in tables and os.getenv('PMU_KPI_HISTORY') == 'true':
            try:
                enregistrer(self, tables, now, source=desired, grid=previous, seulement_changements=True)
            except ValueError as exc:
                print(f'HISTORIQUE_KPI_INCOHERENT {exc}', flush=True)
        count = len(desired) - 1
        print(f'KPI_SHEETS_VERIFIES={count}', flush=True)
        return {KPI_TAB: {'indicateurs_actualises': count if changed else 0, 'indicateurs_verifies': count}}

    def _lire_historique_courant(self, properties):
        from .sync_google_sheets import canonical_headers, lire_feuille_complete

        values = lire_feuille_complete(self.session, self.base, HISTORY, properties, raw_dates=True)
        if not values:
            raise ErreurSynchronisation('Historique sans en-têtes')
        headers = canonical_headers(values[0])
        rows = [dict(zip(headers, row)) for row in values[1:]]
        independent = lire_cles_independantes(self.session, self.base, HISTORY, properties, headers)
        verifier_avant(headers, rows, {}, [], full_source=False, observed_keys=independent)
        return [{name: depuis_nombre(name, value) for name, value in row.items()} for row in rows]

    def synchroniser_tables(self,source,*,scope,full_source=False,allow_structure=False,
                            kpi_source=None,reconcilier=False,reprises=False,lot=False):
        start=time.monotonic();before=(self.session.lectures,self.session.ecritures)
        with verrou_local(self.spreadsheet):
            tables=self.metadata();counts={}
            reconciliation = {'reprises': reprises} if reconcilier else None
            # Vérifier l'historique avant toute publication dans les autres onglets.
            for tab,incoming in sorted(source.items(),key=lambda item:item[0]!=HISTORY):
                if tab not in tables:raise ErreurSynchronisation('Onglet absent : '+tab)
                if not incoming and not full_source and not (reconcilier and tab == 'Courses & Prévisions'):
                    counts[tab]={'lignes_ajoutees':0,'cellules_actualisees':0,'lignes_source':0}
                    continue
                if reconcilier and tab == 'Courses & Prévisions' and 'historique' not in reconciliation:
                    reconciliation['historique'] = self._lire_historique_courant(tables[HISTORY])
                counts[tab]=self._synchroniser_onglet(tab,incoming,tables[tab],
                    full_source=full_source,allow_structure=allow_structure,reconciliation=reconciliation,lot=lot)
            if kpi_source is not None:
                counts.update(self._synchroniser_kpi(tables,kpi_source,
                    courses_verifiees=reconciliation.get('courses') if reconcilier else None,
                    verifier_cotes=scope == 'CORRESPONDANCES_GENY'))
        print('SHEETS_MOTEUR_UNIQUE '+json.dumps({'perimetre':scope,
            'lectures_api':self.session.lectures-before[0],'ecritures_api':self.session.ecritures-before[1],
            'duree_secondes':round(time.monotonic()-start,3)},ensure_ascii=False),flush=True)
        if reprises:
            counts['publications_a_reprendre'] = reconciliation.get('publications_a_reprendre', [])
        return counts

    def synchroniser_cycle(self,include_kpi=True):
        from .sync_google_sheets import SHEET_TABS
        source=self.source()
        return self.synchroniser_tables({tab:source[tab] for tab in SHEET_TABS},scope='CYCLE_PMU',
            full_source=True,allow_structure=True,kpi_source=source if include_kpi else None,reconcilier=True)

    def synchroniser_cheval(self,horse,*,include_kpi=True,include_courses=True):
        ident = str(horse['geny']['id'])
        source = self.source() if include_kpi else None
        history = ({key: row for key, row in source[HISTORY].items()
                    if str(row.get('identifiant_cheval')) == ident}
                   if source is not None else self._source_historique({ident}))
        if not history and horse.get('nombre_performances')!=0:
            raise ErreurSynchronisation('Aucune performance a synchroniser pour '+ident)
        tables = {HISTORY: history}
        if include_courses:
            tables['Courses & Prévisions'] = {}
        return self.synchroniser_tables(tables,scope='CHEVAL' if include_courses else 'RATTRAPAGE',
            kpi_source=source,reconcilier=include_courses)

    def _source_historique(self, ids):
        from .sync_google_sheets import RETIRED_SHEET_COLUMNS, source_historique

        return {key: {field: value for field, value in row.items()
                      if field not in RETIRED_SHEET_COLUMNS[HISTORY]}
                for key, row in source_historique(self.cache, ids).items()}

    def synchroniser_lot(self, chevaux):
        """Publier plusieurs chevaux sous le même verrou, puis répartir la preuve par ID."""
        ids = {str(horse['geny']['id']) for horse in chevaux if horse.get('geny')}
        source = self._source_historique(ids) if ids else {}
        presents = {str(row['identifiant_cheval']) for row in source.values()}
        if not presents:
            return {}
        result = self.synchroniser_tables({HISTORY: source}, scope='LOT_GENY', lot=True)[HISTORY]
        return {
            ident: {HISTORY: {
                'controle': result['controle'],
                'lignes_ajoutees': result['ajouts_par_cheval'].get(ident, 0),
                'cellules_actualisees': result['updates_par_cheval'].get(ident, 0),
            }}
            for ident in presents
        }

    def inventaire_rattrapage(self):
        """Lecture complète seule : inventaire et preuve des clés déjà publiées."""
        from .sync_google_sheets import lire_feuille_complete,canonical_headers,reconcilier_cles_historiques
        from .identites_chevaux import source_identifiant
        with verrou_local(self.spreadsheet):
            tables=self.metadata();horses=[];seen=set();keys=set();rows=[];control=None
            for tab in (HISTORY,'Courses & Prévisions'):
                if tab not in tables:raise ErreurSynchronisation('Onglet absent : '+tab)
                values=lire_feuille_complete(self.session,self.base,tab,tables[tab])
                if not values:raise ErreurSynchronisation('Onglet sans en-tetes : '+tab)
                headers=canonical_headers(values[0])
                data=[dict(zip(headers,row)) for row in values[1:]]
                if tab==HISTORY:
                    rows=data
                    independent=lire_cles_independantes(self.session,self.base,tab,tables[tab],headers)
                    control=verifier_apres(verifier_avant(headers,data,{},[],
                        full_source=False,observed_keys=independent),data)
                    keys={str(row.get('cle_performance','')) for row in data}
                for row in data:
                    if not row.get('cheval') and not row.get('identifiant_cheval'):continue
                    identity=(tab,str(row.get('identifiant_cheval','')),str(row.get('cheval','')),
                              str(row.get('course_key','')),str(row.get('numero','')),
                              source_identifiant(row.get('identifiant_cheval'),row.get('source_url')))
                    if identity in seen:continue
                    seen.add(identity)
                    horses.append({'nom':row.get('cheval',''),
                        'id':str(row.get('identifiant_cheval','')) if tab==HISTORY else '',
                        'source_url':row.get('source_url','') if tab==HISTORY else '',
                        'engagement':row.get('course_key',''), 'numero':str(row.get('numero','')),
                        'origine':'SHEETS:'+tab})
            expected={}
            for row in reconcilier_cles_historiques(rows,self.source()[HISTORY]).values():
                expected.setdefault(str(row.get('identifiant_cheval','')),set()).add(row['cle_performance'])
            return {'capture_utc':datetime.now(timezone.utc).isoformat(),'chevaux':horses,
                'ids_couverts':[ident for ident,wanted in expected.items() if wanted<=keys],
                'lignes_historique':len(rows),'controle':control}

    def synchroniser_correspondances(self, *, include_kpi=False, reprises=False, avis_geny=False):
        """Actualiser les diagnostics courants sur les lignes déjà publiées."""
        from .sync_google_sheets import AVIS_GENY_COLUMNS

        source = self.source() if include_kpi or avis_geny else {}
        tab = 'Courses & Prévisions'
        champs = ('course_key', 'numero', 'cheval', *AVIS_GENY_COLUMNS)
        avis = {key: {champ: row[champ] for champ in champs if row.get(champ)}
                for key, row in source.get(tab, {}).items()
                if avis_geny and row.get('course_key') and row.get('numero')
                and any(row.get(champ) for champ in AVIS_GENY_COLUMNS)}
        return self.synchroniser_tables({tab: avis}, scope='CORRESPONDANCES_GENY',
            reconcilier=True, reprises=reprises, kpi_source=source if include_kpi else None)

    def synchroniser_kpi(self):
        with verrou_local(self.spreadsheet):return self._synchroniser_kpi(self.metadata(),self.source(),relire_courses=True)
