"""Filtre métier trot France P1/P2, sans déduction hasardeuse.

Seuils P2 configurables dans ce module, et non des règles PMU officielles.
La source de chaque élément doit être issue du programme PMU pré-départ.
"""
from __future__ import annotations
import re
import unicodedata

# Priorité P2 : hippodromes français où les réunions de trot sont suivies.
# Il s'agit d'une liste éditoriale de suivi, pas d'une classification officielle.
HIPPODROMES_P2 = frozenset({
    'enghien', 'caen', 'cabourg', 'laval', 'le mans', 'nantes',
    'cagnes sur mer', 'marseille borely', 'lyon parilly', 'lyon la soie',
    'toulouse', 'agen', 'beaumont de lomagne', 'mauquenchy', 'reims',
    'amiens', 'chartres', 'graignes', 'vire', 'rouen mauquenchy',
    'angers', 'bordeaux le bouscat', 'meslay du maine', 'pontchateau',
    'la capelle', 'le croise laroche', 'saint malo', 'vichy',
})
ALLOCATION_P1_EUR = 40000
DEBUT_PERIMETRE_VINCENNES_40K = "2026-12-16"
MOTIF_HORS_PERIMETRE_VINCENNES_40K = "HORS_PERIMETRE_VINCENNES_40K"
ALLOCATION_MIN_P2_EUR = 12000
PARTANTS_MIN_P2 = 8

def normaliser(value):
    value = unicodedata.normalize('NFD',str(value or '').casefold())
    value = ''.join(c for c in value if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+',' ',value).strip()

def normaliser_hippodrome(value):
    """Identifiant canonique local : supprime les préfixes PMU sans confondre les sites."""
    hp=normaliser(value)
    hp=re.sub(r'^(?:hippodrome\s+(?:de\s+|d\s+|du\s+|des\s+|de\s+la\s+|de\s+l\s+)?)', '', hp)
    hp=re.sub(r'^paris\s+', '', hp)
    # Les qualifications officielles demeurent : Lyon-Parilly != Lyon-La-Soie.
    if hp == "rouen mauquenchy":
        return "mauquenchy"
    return hp.strip()

def signature_hippodrome(nom):
    mots = nom.split()
    if mots and mots[0] in {'le', 'la', 'les', 'l'}:
        mots = mots[1:]
    return ' '.join(mot for mot in mots if mot != 'sur')


HIPPODROMES_EXCLUS = frozenset({
    'graignes', 'graignes le fresne', 'vire', 'vire normandie', 'chartres',
})


def hippodrome_exclu(nom):
    # Le référentiel d'identité reste disponible pour les carrières des chevaux.
    return signature_hippodrome(normaliser_hippodrome(nom)) in HIPPODROMES_EXCLUS


def construire_referentiel(hippodromes):
    signatures = {}
    for nom in hippodromes:
        signatures.setdefault(signature_hippodrome(nom), set()).add(nom)
    return signatures


SIGNATURES_P2 = construire_referentiel(HIPPODROMES_P2)


def resoudre_hippodrome_p2(nom):
    if nom in HIPPODROMES_P2:
        return nom, 'EXACT'
    candidats = SIGNATURES_P2.get(signature_hippodrome(nom), ())
    if len(candidats) == 1:
        return next(iter(candidats)), 'VARIANTE_UNIVOQUE'
    return None, 'AMBIGU' if candidats else 'INCONNU'


def discipline_course(course, reunion):
    """Priorité au champ propre à la course ; réunion utilisable si unique."""
    values=[]
    for field in ('specialite','specialiteCourse','discipline','typeCourse'):
        v=course.get(field)
        if isinstance(v,dict):
            values.extend(v.get(k) for k in ('code','libelle','nom','value'))
        elif isinstance(v,(str,int)): values.append(v)
    if not any(v is not None and str(v).strip() for v in values):
        v=reunion.get('specialites',[])
        if isinstance(v,list) and len(v)==1: values.append(v[0])
        elif isinstance(v,str):values.append(v)
    codes=[]
    for v in values:
        label=normaliser(v)
        if label in {'trot attele','attele','trot a l attele','trot attele'} or 'trot attele' in label:
            codes.append('TROT_ATTELE')
        elif label in {'trot monte','monte'} or 'trot monte' in label:
            codes.append('TROT_MONTE')
        elif label=='trot': codes.append('TROT_SOUS_TYPE_INCONNU')
        elif label: codes.append('AUTRE')
    codes=set(codes)
    if len(codes)==1:return codes.pop()
    return 'DISCIPLINE_NON_VERIFIEE' if not codes else 'DISCIPLINE_AMBIGUE'

def allocation_eur(course):
    for k in ('montantPrix','allocation','allocationTotale','dotation','montantAllocation'):
        v=course.get(k)
        if isinstance(v,dict):v=v.get('montant') or v.get('valeur')
        if isinstance(v,(int,float)) and v>=0:return int(v)
        if isinstance(v,str):
            x=re.sub(r'[^0-9]','',v)
            if x:return int(x)
    return None

def groupe_course(course):
    for k in ('categorie','categorieCourse','typeEpreuve','groupe','niveau','libelle','libelleCourt'):
        v=course.get(k)
        if isinstance(v,dict): v=' '.join(str(z) for z in v.values() if z is not None)
        s=normaliser(v)
        if re.search(r'\bgroupe\s*(?:1|2|3|i|ii|iii)\b',s) or re.search(r'\bg[123]\b',s):return True
    return False

def indicateur_quinte(course):
    """Prendre uniquement un type de pari explicite du programme de cette course."""
    valeurs = [course.get(k) for k in ('quintePlus', 'isQuintePlus', 'isQuinte')]
    if any(v is True for v in valeurs):
        return True
    for cle in ('paris', 'typesParis', 'parisTypes', 'typePari'):
        entrées = course.get(cle)
        for valeur in (entrées if isinstance(entrées, (list, tuple)) else (entrées,)):
            champs = [valeur.get(k) for k in ('typePari', 'code', 'libelle', 'type')] if isinstance(valeur, dict) else [valeur]
            if any(normaliser(v) in {'quinte plus', 'e quinte plus', 'quinte', 'e quinte'} for v in champs):
                return True
    return False


def exception_sportive(course, discipline):
    if discipline != 'TROT_ATTELE':
        return None
    if indicateur_quinte(course):
        return 'QUINTE_PLUS'
    nom = normaliser(course.get('libelle') or course.get('nom') or course.get('libelleCourt'))
    conditions = course.get('conditions')
    titre = re.split(r'\s+-\s*(?=att[eé]l|mont[eé])', conditions or '', maxsplit=1, flags=re.I)
    entete = normaliser(titre[0]) if len(titre) == 2 else ''
    if re.search(r'\bamerique races q[1-6]\b', f'{nom} {entete}'):
        return 'AMERIQUE_RACES'
    if (re.match(r'^(?:finale (?:du )?)?grand national du trot(?: |$)', nom)
            and not re.search(r'\b(?:amateurs|apprentis|jockeys)\b', nom)):
        return 'GRAND_NATIONAL_DU_TROT'
    champs = [course.get(k) for k in ('categorie', 'categorieCourse', 'typeEpreuve', 'groupe', 'niveau')]
    for valeur in [*champs, entete]:
        valeurs = valeur.values() if isinstance(valeur, dict) else (valeur,)
        if any(re.search(r'\b(?:groupe\s*(?:1|2|i|ii)|g[12])\b', normaliser(v)) for v in valeurs):
            return 'GROUPE_I_II'
    if normaliser(course.get('groupe')) in ('1', '2', 'i', 'ii'):
        return 'GROUPE_I_II'
    return None


def motif_vincennes_40k(course, hippodrome, discipline, allocation):
    if normaliser_hippodrome(hippodrome) == 'vincennes':
        return 'VINCENNES'
    if allocation is not None and allocation > ALLOCATION_P1_EUR:
        return 'ALLOCATION_SUPERIEURE_40000'
    return exception_sportive(course, discipline)


def hors_perimetre_restreint(course):
    """Reconnaître aussi les archives J/J+1 préparées avant l'activation."""
    if course.get('motif_selection') == MOTIF_HORS_PERIMETRE_VINCENNES_40K:
        return True
    if (str(course.get('date') or '') < DEBUT_PERIMETRE_VINCENNES_40K
            or not course.get('hippodrome') or not course.get('discipline')):
        return False
    return not motif_vincennes_40k(
        {**(course.get('parametres_pmu') or {}), **course},
        course['hippodrome'], course['discipline'], course.get('allocation_eur'))


def niveau(course,reunion,hippodrome,nombre_partants,*,jour=None):
    """Retourne (niveau, motif, meta). None => exclusion traçable."""
    discipline=discipline_course(course,reunion)
    allocation=allocation_eur(course)
    hp=normaliser_hippodrome(hippodrome)
    groupe=groupe_course(course)
    meta={'discipline':discipline,'allocation_eur':allocation,'groupe':groupe,
          'hippodrome':hippodrome,'hippodrome_normalise':hp,'nombre_partants':nombre_partants}
    if hippodrome_exclu(hp):
        return None, 'HIPPODROME_EXCLU', meta
    if discipline not in ('TROT_ATTELE','TROT_MONTE','TROT_SOUS_TYPE_INCONNU'):
        reason='DISCIPLINE_INCONNUE' if discipline=='DISCIPLINE_NON_VERIFIEE' else 'HORS_TROT'
        return None,reason,meta
    if jour and jour >= DEBUT_PERIMETRE_VINCENNES_40K:
        motif = motif_vincennes_40k(course, hp, discipline, allocation)
        return ('P1', motif, meta) if motif else (None, MOTIF_HORS_PERIMETRE_VINCENNES_40K, meta)
    if hp=='vincennes' or groupe or allocation is not None and allocation>=ALLOCATION_P1_EUR:
        return 'P1','VINCENNES' if hp=='vincennes' else 'GROUPE' if groupe else 'ALLOCATION_ELEVEE',meta
    if discipline == 'TROT_ATTELE':
        hp_p2, rapprochement = resoudre_hippodrome_p2(hp)
        meta.update(hippodrome_p2=hp_p2, rapprochement_hippodrome=rapprochement)
        if rapprochement == 'AMBIGU':
            return None, 'HIPPODROME_AMBIGU', meta
    else:
        hp_p2 = hp
    if hp_p2 not in HIPPODROMES_P2:
        return None,'HIPPODROME_HORS_SELECTION',meta
    if nombre_partants < PARTANTS_MIN_P2:return None,'EFFECTIF_INSUFFISANT_P2',meta
    if allocation is not None and allocation<ALLOCATION_MIN_P2_EUR:
        return None,'ALLOCATION_INFERIEURE_SEUIL_P2',meta
    return 'P2','HIPPODROME_MAJEUR_P2' if allocation is not None else 'HIPPODROME_MAJEUR_ALLOCATION_INCONNUE',meta
