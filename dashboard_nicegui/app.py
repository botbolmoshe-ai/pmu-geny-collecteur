"""Standalone read-only PMU dashboard for Render."""
import asyncio
import hmac
import json
import os
import time
import tomllib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from collections import defaultdict
from pathlib import Path

from google.oauth2.service_account import Credentials
from google.auth.transport.requests import AuthorizedSession
from nicegui import app, ui
from simulation_view import CAMPAIGN_FIELDS, FIELDS as SIM_FIELDS, campaign_rows, summary as simulation_summary
from performance import METHODS, evaluate, metrics, common, winner_metrics
from history_view import render_history
from model_comparison import MODELS, COLORS, LABELS, comparison_index, predictions, enrich_performance
from registry_views import (
    REF, TANDEM, COMPARE, VIEWS, FIELDS, PROFILES, DETAIL, coverage_comments,
    parse_view, filter_view, profiles_in,
)

PARIS = ZoneInfo('Europe/Paris')
UTC = timezone.utc
RESPONSIVE_CSS = Path(__file__).with_name('responsive.css').read_text(encoding='utf-8')
CACHE = {}
VIEWS_CACHE = {}
LOCK = asyncio.Lock()
TABS = ['Courses & Prévisions', 'Résultats & Analyse', 'Data Quality & KPI']
PASSWORD = os.environ.get('APP_PASSWORD', '')
SECRET = os.environ.get('STORAGE_SECRET', '')
SID = os.environ.get('GOOGLE_SHEETS_ID', '')
if len(SECRET) < 32 or len(PASSWORD) < 16 or not SID:
    raise RuntimeError('Configure APP_PASSWORD (16+), STORAGE_SECRET (32+) and GOOGLE_SHEETS_ID')

class CredentialConfigError(Exception):
    pass

def credentials():
    raw = os.environ.get('GOOGLE_SHEETS_SERVICE_ACCOUNT_TOML', '')
    if raw:
        parsed = tomllib.loads(raw)
        info = parsed.get('google_service_account', parsed)
    else:
        info = json.loads(os.environ['GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON'])
    if not isinstance(info, dict):
        raise CredentialConfigError('Le compte de service doit être un objet TOML ou JSON.')
    info = dict(info)
    missing = [k for k in ('client_email', 'token_uri', 'private_key') if not isinstance(info.get(k), str) or not info[k].strip()]
    if missing:
        raise CredentialConfigError('Champs manquants : ' + ', '.join(missing))
    info['private_key'] = info['private_key'].replace('\\r\\n', '\n').replace('\\n', '\n').replace('\r\n', '\n').strip() + '\n'
    if not info['private_key'].startswith('-----BEGIN PRIVATE KEY-----\n') or not info['private_key'].endswith('-----END PRIVATE KEY-----\n'):
        raise CredentialConfigError('Clé privée PEM incomplète : vérifier BEGIN/END PRIVATE KEY et les retours à la ligne.')
    try:
        return Credentials.from_service_account_info(info, scopes=['https://www.googleapis.com/auth/spreadsheets.readonly'])
    except (ValueError, TypeError) as exc:
        raise CredentialConfigError('Clé privée PEM non lisible : recopier la clé originale complète.') from exc

def fetch_registry():
    with AuthorizedSession(credentials()) as session:
        response = session.get(f'https://sheets.googleapis.com/v4/spreadsheets/{SID}/values:batchGet',
            params=[('ranges', "'" + tab + "'") for tab in TABS] + [('valueRenderOption', 'UNFORMATTED_VALUE')], timeout=30)
        response.raise_for_status()
        ranges = response.json()['valueRanges']
    if len(ranges) != len(TABS):
        raise ValueError('Incomplete registry')
    out = {}
    for tab, value in zip(TABS, ranges):
        rows = value.get('values', [])
        out[tab] = [{field: registry_value(field, value) for field, value in zip(rows[0], row)}
                    for row in rows[1:] if row] if rows else []
    return out

async def registry(force=False):
    async with LOCK:
        if force or not CACHE or time.monotonic() - CACHE['time'] >= 120:
            data = await asyncio.to_thread(fetch_registry)
            CACHE.update(data=data, time=time.monotonic(), loaded=datetime.now(PARIS))
        return CACHE['data'], CACHE['loaded']

def registry_value(field, value):
    # Counters must not display as dates because of old cell formats.
    if type(value) not in (int, float):
        return value
    if field == 'Date' or field == 'Départ (Paris)' or field.endswith(' UTC'):
        zone = PARIS if field == 'Départ (Paris)' else UTC
        try:
            dt = (datetime(1899, 12, 30) + timedelta(days=value)).replace(tzinfo=zone)
            if field == 'Date':
                return dt.date().isoformat()
            if dt.utcoffset() == dt.replace(fold=1).utcoffset():
                return dt.isoformat()
        except (OverflowError, ValueError):
            pass
    return value


def display_quality(row):
    # Preserve the readable percentage display of the former formatted API.
    view = dict(row)
    percent = {'Complétude'}
    if row.get('Unité') == '%':
        percent |= {'Valeur (automatique)', 'Cible', 'Écart à la cible'}
    for field in percent:
        if type(view.get(field)) in (int, float):
            view[field] = f'{100*view[field]:.1f}%'.replace('.', ',')
    return view


def fetch_view(tab):
    with AuthorizedSession(credentials()) as session:
        response = session.get(f'https://sheets.googleapis.com/v4/spreadsheets/{SID}/values:batchGet',
            params=[('ranges', f"'{tab}'!A:{VIEWS[tab][0]}"),
                    ('valueRenderOption', 'FORMATTED_VALUE')], timeout=30)
        response.raise_for_status()
        ranges = response.json()['valueRanges']
    if len(ranges) != 1:
        raise ValueError('Onglet indisponible')
    return parse_view(tab, ranges[0].get('values', []))


async def registry_view(tab, force=False):
    async with LOCK:
        cached = VIEWS_CACHE.get(tab)
        if force or not cached or time.monotonic() - cached['time'] >= 120:
            data = await asyncio.to_thread(fetch_view, tab)
            cached = VIEWS_CACHE[tab] = dict(data=data, time=time.monotonic())
        return cached['data']


def day_of(value):
    text = str(value or '').strip()
    for fmt in ('%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return ''

def departure(row):
    try:
        dt = datetime.fromisoformat(str(row.get('Départ (Paris)', '')).replace('Z', '+00:00'))
        return dt.astimezone(PARIS) if dt.tzinfo else None
    except ValueError:
        return None

def hour(row):
    dt = departure(row)
    return dt.strftime('%Hh%M') if dt else '—'

def group_courses(rows, day, hip):
    groups = defaultdict(list)
    for row in rows:
        key = row.get('Clé course (technique)')
        if key and day_of(row.get('Date')) == day and (hip == 'Tous' or hip == row.get('Hippodrome')):
            groups[key].append(row)
    return dict(sorted(groups.items(), key=lambda item: departure(item[1][0]) or datetime.max.replace(tzinfo=UTC)))

def top(rows, method):
    for prefix in {'Direct': ['TOP3 direct'], 'ML': ['ML'], 'Cotes': ['Cotes']}[method]:
        picks = [r for r in rows if str(r.get(prefix+' · Sélection', '')).upper() == 'OUI']
        try:
            ranks = [int(r[prefix+' · Rang']) for r in picks]
            nums = [int(r['N°']) for r in picks]
        except (ValueError, KeyError, TypeError):
            continue
        if len(picks) == 3 and set(ranks) == {1,2,3} and len(set(nums)) == 3 and all(
            r.get('Non-partant (NP)') == 'PARTANT' or (method == 'Cotes' and r.get('Non-partant (NP)') not in ('NON_PARTANT',)) for r in picks):
            return [r for _,r in sorted(zip(ranks,picks))]
    return []

def table(rows, fields):
    if not rows:
        ui.label('Aucune donnée disponible pour cette sélection.').classes('text-grey')
        return
    cols = [{'name': f, 'label': f, 'field': f, 'align': 'left', 'sortable': True} for f in fields]
    ui.label('Faites défiler le tableau pour voir les autres colonnes.').classes('pmu-scroll-hint text-xs text-slate-600')
    ui.table(columns=cols, rows=[{**{f: str(r.get(f, '')) for f in fields}, '_row': i} for i,r in enumerate(rows)], row_key='_row', pagination=15).classes('pmu-data-table').props('dense wrap-cells')

@app.get('/health')
def health():
    return {'status': 'ok'}

@ui.page('/')
async def index():
    ui.add_css(RESPONSIVE_CSS)
    if not app.storage.user.get('authenticated'):
        with ui.card().classes('absolute-center pmu-login'):
            ui.label('PMU Intelligence').classes('text-2xl font-bold')
            ui.label('Accès privé')
            pwd = ui.input('Mot de passe', password=True, password_toggle_button=True).classes('w-full')
            def login():
                if hmac.compare_digest(str(pwd.value or '').encode(), PASSWORD.encode()):
                    app.storage.user['authenticated'] = True
                    ui.navigate.to('/')
                else:
                    ui.notify('Accès refusé', type='negative')
            ui.button('Connexion', on_click=login).classes('w-full')
            pwd.on('keydown.enter', login)
        return
    state = {'page': 'Accueil', 'day': datetime.now(PARIS).date().isoformat(), 'hip': 'Tous', 'race': None, 'perf_days': '30', 'perf_hip': 'Tous', 'perf_jalon': 'Tous', 'perf_scope': 'Commun disponible', 'history_horse': '', 'ref_tab': REF, 'ref_horse': '', 'ref_profile': 'Tous', 'course_profile': 'Tous'}
    methods = ('Direct','ML','Cotes')
    with ui.header().classes('pmu-header items-center justify-between bg-slate-900 text-white'):
        ui.button(icon='menu', on_click=lambda: drawer.toggle()).props('flat color=white aria-label=Menu')
        ui.label('PMU Intelligence').classes('pmu-header-title font-bold')
        def logout():
            app.storage.user.clear()
            ui.navigate.to('/')
        ui.button(icon='logout', on_click=logout).props('flat color=white aria-label=Déconnexion')
    async def set_page(name, race=None, horse=''):
        state.update(page=name, race=race, history_horse=horse)
        await render()
    async def change_day(e):
        state.update(day=e.value, hip='Tous', race=None)
        await render()
    async def change_hip(e):
        state.update(hip=e.value, race=None)
        await render()
    with ui.left_drawer(value=False).props('overlay').classes('bg-slate-50') as drawer:
        for name in ('Accueil','Courses','Prévisions','Résultats','Performance','Historiques des chevaux','Cracks & potentiels','Référentiels','Comparatif ML','Data Quality'):
            async def nav(n=name):
                drawer.hide()
                await set_page(n)
            ui.button(name, on_click=nav).props('flat align=left').classes('w-full')
    with ui.column().classes('pmu-shell gap-3'):
        with ui.element('div').classes('pmu-grid pmu-filters pmu-programme'):
            ui.input('Date', value=state['day'], on_change=change_day).props('type=date')
            hip_select = ui.select(['Tous'], value='Tous', label='Hippodrome', on_change=change_hip).classes('pmu-select')
            async def refresh():
                await render(force=True)
            ui.button('Actualiser', icon='refresh', on_click=refresh).props('outline')
        body = ui.column().classes('pmu-body gap-3')
    async def render(force=False):
        body.clear()
        with body:
            if state['page'] == 'Historiques des chevaux':
                ui.label(state['page']).classes('text-2xl font-bold')
                await render_history(credentials, SID, force, horse=state['history_horse'])
                return
            if state['page'] in ('Référentiels', 'Comparatif ML'):
                comp = state['page'] == 'Comparatif ML'
                tab = COMPARE if comp else state['ref_tab']
                ui.label(tab).classes('text-2xl font-bold')
                async def ref_change(field, e):
                    state[field] = e.value
                    await render()
                if comp:
                    ui.label('Modèles figés sur la même photo H−2, distincts du ML actif. Aucun nouveau calcul.').classes('text-sm')
                    options = dict(day=state['day'])
                else:
                    ui.label("Référentiel courant · distinct du contexte archivé d'une prédiction.").classes('text-sm')
                    with ui.element('div').classes('pmu-grid pmu-filters'):
                        ui.select([REF, TANDEM], value=tab, label='Onglet',
                                  on_change=lambda e: ref_change('ref_tab', e)).classes('pmu-select')
                        search = ui.input('Nom ou ID du cheval', value=state['ref_horse']).classes('w-full')
                        async def chercher():
                            state['ref_horse'] = search.value or ''
                            await render()
                        ui.button('Rechercher', on_click=chercher).props('outline')
                        search.on('keydown.enter', chercher)
                        if tab == REF:
                            ui.select(['Tous', *PROFILES], value=state['ref_profile'], label='Profil',
                                      on_change=lambda e: ref_change('ref_profile', e)).classes('pmu-select')
                    options = dict(horse=state['ref_horse'], profile=state['ref_profile'])
                    if tab == TANDEM:
                        ui.label("Tandems distinctifs : comparaison du duo au reste de la carrière. Vide = pas d'écart retenu ou recul insuffisant.").classes('text-sm')
                try:
                    shown = filter_view(tab, await registry_view(tab, force), **options)
                except Exception:
                    ui.label('Onglet indisponible ou schéma modifié. Les autres vues restent accessibles.').classes('text-orange-800')
                    return
                ui.label(f'{len(shown)} lignes publiées').classes('text-sm')
                if len(shown) > 250:
                    ui.label('250 premières lignes affichées. Affinez la recherche par nom, ID ou profil.').classes('text-sm')
                table(shown[:250], FIELDS[tab])
                return
            try:
                data, loaded = await registry(force)
            except Exception as exc:
                status = getattr(getattr(exc, 'response', None), 'status_code', None)
                if isinstance(exc, CredentialConfigError):
                    reason = str(exc)
                elif isinstance(exc, tomllib.TOMLDecodeError):
                    reason = 'Format TOML invalide : recopier le bloc [google_service_account] complet.'
                elif isinstance(exc, json.JSONDecodeError):
                    reason = 'Format JSON du compte de service invalide.'
                elif isinstance(exc, KeyError) and not os.environ.get('GOOGLE_SHEETS_SERVICE_ACCOUNT_TOML') and not os.environ.get('GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON'):
                    reason = 'Variable du compte de service Google absente.'
                elif status == 403:
                    reason = 'Google Sheets HTTP 403 : vérifier le partage du registre avec le compte de service et activation API.'
                elif status == 404:
                    reason = 'Google Sheets HTTP 404 : vérifier identifiant et partage du registre.'
                elif status == 400:
                    reason = 'Google Sheets HTTP 400 : vérifier les noms des onglets et identifiant du registre.'
                elif type(exc).__name__ in ('MalformedError', 'ValueError', 'DefaultCredentialsError'):
                    reason = 'Configuration du compte de service ou clé privée invalide.'
                elif type(exc).__name__ == 'RefreshError':
                    reason = 'Authentification Google refusée : vérifier la validité du compte de service et de sa clé.'
                else:
                    reason = 'Erreur technique : ' + type(exc).__name__ + (f' (HTTP {status})' if status else '')
                print('Google Sheets diagnostic:', reason, flush=True)
                ui.label(reason).classes('text-red-700')
                return
            rows = data[TABS[0]]
            hips = sorted({r.get('Hippodrome') for r in rows if day_of(r.get('Date')) == state['day'] and r.get('Hippodrome')})
            hip_select.options = ['Tous'] + hips
            hip_select.update()
            groups = group_courses(rows, state['day'], state['hip'])
            ui.label(state['page']).classes('text-2xl font-bold')
            ui.label(f"Date : {state['day']} · {state['hip']} · Lecture : {loaded:%Hh%M} Paris").classes('text-sm text-grey')
            if state['page'] == 'Accueil':
                with ui.element('div').classes('pmu-grid'):
                    for label, value in [('Courses', len(groups)), ('Partants confirmés', sum(r.get('Non-partant (NP)') == 'PARTANT' for g in groups.values() for r in g))] + [(m, sum(bool(top(g,m)) for g in groups.values())) for m in methods]:
                        with ui.card():
                            ui.label(str(value)).classes('text-2xl font-bold')
                            ui.label(label).classes('text-sm')
                now = datetime.now(PARIS)
                upcoming = [(k,g) for k,g in groups.items() if departure(g[0]) and departure(g[0]) > now]
                if upcoming:
                    k,g = upcoming[0]
                    with ui.card().classes('w-full bg-blue-50'):
                        ui.label('Prochain départ prévu').classes('font-bold')
                        ui.label(f"{hour(g[0])} · {g[0].get('Course R/C','')} · {g[0].get('Hippodrome','')} · {g[0].get('Course · Nom PMU','')}")
                meetings = defaultdict(list)
                for k,g in groups.items():
                    r = g[0]
                    meetings[(str(r.get('Course R/C','')).partition('C')[0],r.get('Hippodrome',''))].append((k,g))
                for (reunion,hip), entries in meetings.items():
                    with ui.card().classes('w-full'):
                        ui.label(f'{reunion} — {hip}').classes('text-lg font-bold')
                        for k,g in entries:
                            r=g[0]
                            with ui.element('div').classes('pmu-race-line'):
                                ui.label(hour(r)).classes('text-lg font-bold text-blue-700 pmu-race-time')
                                with ui.column().classes('min-w-0 gap-0'):
                                    ui.label(f"{r.get('Course R/C','')} — {r.get('Course · Nom PMU','')}")
                                    ui.label('Prévisions : '+(', '.join(m for m in methods if top(g,m)) or 'indisponibles')).classes('text-xs text-grey')
                                async def open_race(key=k):
                                    await set_page('Prévisions', key)
                                ui.button('Prévisions', on_click=open_race).props('flat dense')
            elif state['page'] in ('Courses','Prévisions'):
                if not groups:
                    ui.label('Aucune course publiée.')
                    return
                labels = {k: f"{hour(g[0])} · {g[0].get('Course R/C','')} · {g[0].get('Hippodrome','')} · {g[0].get('Course · Nom PMU','')}" for k,g in groups.items()}
                key = state['race'] if state['race'] in groups else next(iter(groups))
                async def select_race(e):
                    state['race'] = e.value
                    await render()
                ui.select(labels, value=key, label='Course', on_change=select_race).classes('w-full pmu-select')
                g = groups[key]
                ui.label(hour(g[0])+' — départ prévu').classes('text-2xl font-bold')
                with ui.element('div').classes('pmu-grid'):
                    for m in methods:
                        with ui.card():
                            ui.label('TOP 3 '+LABELS.get(m,m)).classes('font-bold')
                            picks = top(g,m)
                            ui.label(' · '.join(str(r.get('N°')) for r in picks) or 'Indisponible').classes('text-xl')
                            ui.label(' / '.join(str(r.get('Cheval','')) for r in picks)).classes('text-sm')
                try:
                    alternatives = predictions(g, comparison_index(await registry_view(COMPARE, force)))
                except Exception:
                    alternatives = {}
                ui.label('Autres modèles ML · prévisions H−2 figées').classes('text-sm font-bold')
                with ui.element('div').classes('pmu-grid'):
                    for model in MODELS:
                        with ui.card():
                            ui.label('TOP 3 '+LABELS[model]).classes('font-bold').style(f'color:{COLORS[model]}')
                            pick = alternatives.get(model)
                            if pick:
                                ui.label(' · '.join(map(str, pick['numbers']))).classes('text-xl')
                                ui.label(' / '.join(pick['names'])).classes('text-sm')
                                if not pick['prospective']:
                                    ui.label('Hors mesure prospective').classes('text-xs text-grey')
                            else:
                                ui.label('Non publié ou non vérifiable').classes('text-sm text-grey')
                chevaux = {str(r['Cheval']): f"{r.get('N°', '')} · {r['Cheval']}"
                           for r in g if r.get('Cheval')}
                if chevaux:
                    with ui.element('div').classes('pmu-grid pmu-filters'):
                        choix_cheval = ui.select(chevaux, label='Historique d’un cheval').classes('pmu-select')

                        async def ouvrir_historique():
                            if choix_cheval.value:
                                await set_page('Historiques des chevaux', horse=choix_cheval.value)

                        bouton_historique = ui.button('Voir la carrière', on_click=ouvrir_historique).props('outline')
                        bouton_historique.bind_enabled_from(choix_cheval, 'value', backward=bool)
                coverage = coverage_comments(g)
                ui.label('Commentaires publiés · ' + ' · '.join(
                    f'{source} {n}/{total}' for source, (n, total) in coverage.items())
                    + ' · Statuts et bruits seuls non comptés.').classes('text-sm font-bold')
                async def change_profile(e):
                    state['course_profile'] = e.value
                    await render()
                ui.select(['Tous', *PROFILES], value=state['course_profile'], label='Filtre profil',
                          on_change=change_profile).classes('w-full pmu-select')
                profile = state['course_profile']
                visible = [r for r in g if profile == 'Tous' or profile in profiles_in(r.get('Profil du cheval'))]
                # Current Sheets header is Ferrure; accept the former label as a fallback.
                visible = [{**r, 'Ferrure': r.get('Ferrure') or r.get('Ferrure · Course du jour', '')} for r in visible]
                table(visible,['N°','Cheval','Profil du cheval','Cotes · Valeur','Ferrure','Musique PMU',
                               'Historique · État','Non-partant (NP)', 'Profil · Indices', *DETAIL])
            elif state['page'] == 'Résultats':
                selected = [r for r in data[TABS[1]] if day_of(r.get('Date')) == state['day'] and (state['hip']=='Tous' or r.get('Hippodrome')==state['hip'])]
                ui.label('Simulation fictive · 5 € par course').classes('text-lg font-bold')
                sim = simulation_summary(data[TABS[1]])
                with ui.element('div').classes('pmu-grid'):
                    for title, value in (
                        ('Mises dénouées', f"{sim['stake']:.2f} €"),
                        ('Net cumulé', f"{sim['net']:+.2f} €"),
                        ('ROI cumulé', f"{sim['roi']:.1f} %" if sim['roi'] is not None else 'N/D'),
                        ('Réussite', f"{sim['success']:.1f} %" if sim['success'] is not None else 'N/D'),
                    ):
                        with ui.card():
                            ui.label(title).classes('text-sm')
                            ui.label(value).classes('text-xl font-bold')
                ui.label(f"Campagne complète : {sim['n']} sélections, {sim['pending']} en attente. Cote gagnant indicative ; rapport e-PMU définitif pour le calcul.").classes('text-sm text-grey')
                ui.label('Toute la campagne, indépendamment du filtre de date et d’hippodrome. Aucun pari réel.').classes('text-sm text-grey')
                table([{k: v if v is not None else '' for k, v in r.items()}
                       for r in campaign_rows(data[TABS[1]])], CAMPAIGN_FIELDS)
                ui.label('Résultats de la journée sélectionnée').classes('text-lg font-bold')
                table(selected,['Course R/C','Hippodrome','Arrivée · N° officiels','TOP3 direct · Chevaux','TOP3 ML · Chevaux','Évaluation · Conclusion', *SIM_FIELDS])
            elif state['page'] == 'Performance':
                end = datetime.fromisoformat(state['day']).date()
                start = end - timedelta(days=int(state['perf_days'])-1)
                ui.label(f'Période : {start:%d/%m/%Y} – {end:%d/%m/%Y} · Trot du périmètre').classes('font-bold')
                ui.label('Résultats officiels et sélections pré-départ conservées. Les cotes peuvent provenir d’un relevé plus proche du départ que le jalon Direct/ML.').classes('text-sm text-grey')
                async def perf_change(field, e):
                    state[field] = e.value
                    await render()
                all_hips = ['Tous'] + sorted({r.get('Hippodrome') for r in data[TABS[1]] if r.get('Hippodrome')})
                with ui.element('div').classes('pmu-grid pmu-filters'):
                    ui.select({'7':'7 jours','30':'30 jours','60':'60 jours','90':'90 jours','365':'365 jours'}, value=state['perf_days'], label='Période', on_change=lambda e: perf_change('perf_days', e)).classes('pmu-select')
                    ui.select(all_hips, value=state['perf_hip'], label='Hippodrome performance', on_change=lambda e: perf_change('perf_hip', e)).classes('pmu-select')
                    ui.select(['Tous','H-3','H-2'], value=state['perf_jalon'], label='Jalon Direct/ML', on_change=lambda e: perf_change('perf_jalon', e)).classes('pmu-select')
                    ui.select(['Commun disponible','Commun 3 méthodes','Individuel'], value=state['perf_scope'], label='Comparaison', on_change=lambda e: perf_change('perf_scope', e)).classes('pmu-select')
                eligible = evaluate(data[TABS[1]], rows, start.isoformat(), end.isoformat(), state['perf_hip'], state['perf_jalon'],
                                    disciplines=('TROT_ATTELE', 'TROT_MONTE'))
                try:
                    eligible = enrich_performance(eligible, rows, data[TABS[1]],
                                                   comparison_index(await registry_view(COMPARE, force)))
                except Exception:
                    ui.label('Comparatif ML indisponible ; méthodes historiques conservées.').classes('text-sm text-orange-800')
                all_methods = (*METHODS, *MODELS)
                available = [m for m in all_methods if any(m in r for r in eligible)]
                scope = state['perf_scope']
                compared = list(METHODS) if scope == 'Commun 3 méthodes' else available
                sample = common(eligible, compared) if compared and scope != 'Individuel' else eligible
                ui.label(f'{len(eligible)} courses évaluées · {len(sample)} dans le périmètre affiché · {", ".join(compared) or "aucun modèle disponible"}').classes('text-sm')
                colors = COLORS
                displayed = list(METHODS) if scope == 'Commun 3 méthodes' else list(all_methods)
                with ui.element('div').classes('pmu-grid'):
                    for m in displayed:
                        k = metrics(sample,m)
                        total = metrics(eligible,m)['n']
                        with ui.card():
                            ui.label('TOP3 '+LABELS.get(m,m)).classes('font-bold').style(f'color:{colors[m]}')
                            ui.label(f"{k['mean']:.2f} / 3" if k['n'] else 'N/D').classes('text-2xl font-bold')
                            ui.label(f"{k['n']} courses · {total} disponibles").classes('text-xs')
                            if k['n']:
                                ui.label(f"≥2/3 : {k['two']:.1f}% · 3/3 : {k['three']:.1f}%").classes('text-sm')
                                winner = winner_metrics(sample, m)
                                n = winner['n']
                                first, top3 = winner['first'], winner['top3']
                                ui.label(f'Vainqueur classé 1er · {first}/{n} ({first/n:.1%})').classes('text-sm')
                                ui.label(f'Vainqueur dans le TOP3 · {top3}/{n} ({top3/n:.1%})').classes('text-sm')
                dates = sorted({r['date'] for r in sample})
                series = []
                for m in displayed:
                    if not any(m in r for r in sample):
                        continue
                    values = []
                    for d in dates:
                        k = metrics([r for r in sample if r['date']<=d],m)
                        values.append(round(k['mean'],3) if k['n'] else None)
                    series.append({'name':LABELS.get(m,m),'type':'line','data':values,'connectNulls':False,'itemStyle':{'color':colors[m]}})
                if series:
                    ui.label('Évolution cumulée — chevaux retrouvés par course').classes('text-lg font-bold')
                    ui.echart({'tooltip':{'trigger':'axis'},'legend':{'bottom':0,'type':'scroll'},'grid':{'left':45,'right':20,'bottom':70},'xAxis':{'type':'category','data':dates},'yAxis':{'type':'value','min':0,'max':3},'series':series}).classes('w-full h-72')
                    ui.label('Répartition des scores par modèle').classes('text-lg font-bold')
                    ui.echart({'tooltip':{'trigger':'axis'},'legend':{'bottom':0,'type':'scroll'},'grid':{'left':50,'right':20,'bottom':55},'xAxis':{'type':'category','data':['0/3','1/3','2/3','3/3']},'yAxis':{'type':'value','name':'Courses'},'series':[{'name':LABELS.get(m,m),'type':'bar','data':metrics(sample,m)['distribution'],'itemStyle':{'color':colors[m]}} for m in displayed if metrics(sample,m)['n']]}).classes('w-full h-64')
                if scope == 'Individuel':
                    ui.label('Attention : échantillons différents, classement des modèles non comparable.').classes('text-amber-800')
                elif 'Cotes' in compared:
                    ui.label('Comparaison sur les mêmes courses, mais pas nécessairement au même instant de capture des cotes.').classes('text-amber-800')
                ui.label('Détail par course').classes('text-lg font-bold')
                table([{**r, **{m:r.get(m,'N/D') for m in displayed}} for r in reversed(sample)], ['date','hip','course','jalon','arrivee',*displayed])
            elif state['page'] == 'Cracks & potentiels':
                table([r for g in groups.values() for r in g if any(p in PROFILES for p in profiles_in(r.get('Profil du cheval')))],['Course R/C','Hippodrome','N°','Cheval','Profil du cheval','Profil · Indices'])
            else:
                quality = [display_quality(r) for r in data[TABS[2]]]
                table(quality, list(quality[0]) if quality else [])
    with body:
        ui.spinner(size='lg')
        ui.label('Chargement du registre Google Sheets…')
    await ui.context.client.connected()
    await render()

ui.run(host='0.0.0.0', port=int(os.environ.get('PORT','10000')), storage_secret=SECRET, reload=False, show=False, title='PMU Intelligence')

