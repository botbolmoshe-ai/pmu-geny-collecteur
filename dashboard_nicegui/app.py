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

from google.oauth2.service_account import Credentials
from google.auth.transport.requests import AuthorizedSession
from nicegui import app, ui

PARIS = ZoneInfo('Europe/Paris')
UTC = timezone.utc
CACHE = {}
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
            params=[('ranges', "'" + tab + "'") for tab in TABS] + [('valueRenderOption', 'FORMATTED_VALUE')], timeout=30)
        response.raise_for_status()
        ranges = response.json()['valueRanges']
    if len(ranges) != len(TABS):
        raise ValueError('Incomplete registry')
    out = {}
    for tab, value in zip(TABS, ranges):
        rows = value.get('values', [])
        out[tab] = [dict(zip(rows[0], row)) for row in rows[1:] if row] if rows else []
    return out

async def registry(force=False):
    async with LOCK:
        if force or not CACHE or time.monotonic() - CACHE['time'] >= 120:
            data = await asyncio.to_thread(fetch_registry)
            CACHE.update(data=data, time=time.monotonic(), loaded=datetime.now(PARIS))
        return CACHE['data'], CACHE['loaded']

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
    for prefix in {'Direct': ['TOP3 direct'], 'ML': ['ML'], 'Cotes': ['Cotes'], 'Hybride': ['TOP3 hybride', 'TOP3 Hybride', 'Hybride']}[method]:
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
    ui.table(columns=cols, rows=[{**{f: str(r.get(f, '')) for f in fields}, '_row': i} for i,r in enumerate(rows)], row_key='_row', pagination=15).classes('w-full').props('dense wrap-cells')

@app.get('/health')
def health():
    return {'status': 'ok'}

@ui.page('/')
async def index():
    if not app.storage.user.get('authenticated'):
        with ui.card().classes('absolute-center w-80 max-w-full'):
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
    state = {'page': 'Accueil', 'day': datetime.now(PARIS).date().isoformat(), 'hip': 'Tous', 'race': None}
    methods = ('Direct','ML','Hybride','Cotes')
    with ui.header().classes('items-center justify-between bg-slate-900 text-white'):
        ui.button(icon='menu', on_click=lambda: drawer.toggle()).props('flat color=white')
        ui.label('PMU Intelligence').classes('text-xl font-bold')
        def logout():
            app.storage.user.clear()
            ui.navigate.to('/')
        ui.button(icon='logout', on_click=logout).props('flat color=white')
    async def set_page(name, race=None):
        state.update(page=name, race=race)
        await render()
    async def change_day(e):
        state.update(day=e.value, hip='Tous', race=None)
        await render()
    async def change_hip(e):
        state.update(hip=e.value, race=None)
        await render()
    with ui.left_drawer(value=False).classes('bg-slate-50') as drawer:
        for name in ('Accueil','Courses','Prévisions','Résultats','Cracks & potentiels','Data Quality'):
            async def nav(n=name):
                await set_page(n)
            ui.button(name, on_click=nav).props('flat align=left').classes('w-full')
    with ui.column().classes('w-full max-w-screen-xl mx-auto p-4 gap-3'):
        with ui.row().classes('w-full items-center'):
            ui.input('Date', value=state['day'], on_change=change_day).props('type=date').classes('w-44')
            hip_select = ui.select(['Tous'], value='Tous', label='Hippodrome', on_change=change_hip).classes('min-w-40 grow')
            async def refresh():
                await render(force=True)
            ui.button('Actualiser', icon='refresh', on_click=refresh).props('outline')
        body = ui.column().classes('w-full gap-3')
    async def render(force=False):
        body.clear()
        with body:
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
                with ui.row().classes('w-full gap-3'):
                    for label, value in [('Courses', len(groups)), ('Partants confirmés', sum(r.get('Non-partant (NP)') == 'PARTANT' for g in groups.values() for r in g))] + [(m, sum(bool(top(g,m)) for g in groups.values())) for m in methods]:
                        with ui.card().classes('grow min-w-32'):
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
                            with ui.row().classes('w-full items-center gap-2'):
                                ui.label(hour(r)).classes('text-lg font-bold text-blue-700 w-16')
                                with ui.column().classes('grow gap-0'):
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
                ui.select(labels, value=key, label='Course', on_change=select_race).classes('w-full')
                g = groups[key]
                ui.label(hour(g[0])+' — départ prévu').classes('text-2xl font-bold')
                with ui.row().classes('w-full'):
                    for m in methods:
                        with ui.card().classes('grow min-w-36'):
                            ui.label('TOP 3 '+m).classes('font-bold')
                            picks = top(g,m)
                            ui.label(' · '.join(str(r.get('N°')) for r in picks) or 'Indisponible').classes('text-xl')
                            ui.label(' / '.join(str(r.get('Cheval','')) for r in picks)).classes('text-sm')
                table(g,['N°','Cheval','Profil du cheval','Cotes · Valeur','Ferrure · Course du jour','Musique PMU','Statut Geny','Non-partant (NP)'])
            elif state['page'] == 'Résultats':
                selected = [r for r in data[TABS[1]] if day_of(r.get('Date')) == state['day'] and (state['hip']=='Tous' or r.get('Hippodrome')==state['hip'])]
                table(selected,['Course R/C','Hippodrome','Arrivée · N° officiels','TOP3 direct · Chevaux','TOP3 ML · Chevaux','Évaluation · Conclusion'])
            elif state['page'] == 'Cracks & potentiels':
                table([r for g in groups.values() for r in g if any(p in str(r.get('Profil du cheval','')) for p in ('Crack','Haut potentiel'))],['Course R/C','Hippodrome','N°','Cheval','Profil du cheval','Profil · Indices'])
            else:
                quality = data[TABS[2]]
                table(quality, list(quality[0]) if quality else [])
    with body:
        ui.spinner(size='lg')
        ui.label('Chargement du registre Google Sheets…')
    await ui.context.client.connected()
    await render()

ui.run(host='0.0.0.0', port=int(os.environ.get('PORT','10000')), storage_secret=SECRET, reload=False, show=False, title='PMU Intelligence')
