"""Lire le crible individuel dans la fiche historique déjà ouverte.
Sans HTTP, sans HTML conservé, et sans rendre l'historique dépendant du crible.
"""
import re
from datetime import timedelta
from pathlib import Path
from .avis_geny import COLONNES, STATUTS, DOSSIER, extraire_engagement, enregistrer
from .echeances_production import lire, instant, selection_predictive, echeances_en_fenetre
from .garde_avis import avant_depart, h2_certifie
from .liaison_chevaux_v22 import nom_normalise, nom_geny_concordant
from .liens_geny_course import lien_valide
from .geny_public import liens_course

DOSSIER_REEMPLOI = "avis_geny_reemploi"

def reutiliser(cache, horse, html, source, capture, *, maintenant):
    cache=Path(cache)
    engagement=str(horse.get("engagement") or "")
    match=re.fullmatch(r"(\d{4}-\d{2}-\d{2})_(R\d+C\d+)",engagement)
    numero=str(horse.get("numero") or "")
    geny=horse.get("geny") or {}
    gid=str(geny.get("id") or "")
    if not (match and numero.isdigit() and html and gid.isdigit()
            and lien_valide(source,gid) and capture<=maintenant):
        return "IDENTITE_OU_CAPTURE_NON_VERIFIEE"
    jour,code=match.groups()
    programme=lire(cache/"sources_pmu"/f"programme_{jour}.json")
    selection=selection_predictive(programme)
    c=selection.get(code)
    if not c:return "HORS_PERIMETRE"
    c=dict(c,date=jour)
    depart=instant(c.get("depart"))
    reference=instant(lire(cache/"jalons/jours"/f"{jour}.json").get("reference_utc"))
    if reference is None:
        reference=min((d for x in selection.values() if (d:=instant(x.get("depart")))),default=None)
    h2=echeances_en_fenetre(reference).get("H2") if reference else None
    if not (depart and h2 and capture<h2 and maintenant<h2 and avant_depart(cache,c,capture)
            and avant_depart(cache,c,maintenant) and not h2_certifie(cache,c,maintenant)):
        return "HORS_FENETRE"
    p=lire(cache/"partants_actuels"/f"{engagement}.json").get("chevaux",{}).get(numero,{})
    if p.get("statut_np")!="PARTANT" or nom_normalise(p.get("nom"))!=nom_normalise(horse.get("nom")):
        return "PARTANT_NON_CONFIRME"
    if p.get("id_pmu") and horse.get("id_pmu")!=p["id_pmu"]:
        return "IDENTITE_PMU_INCOHERENTE"
    # Réutiliser une preuve déjà établie; jamais de nouvelle recherche ni de rapprochement à partir du seul nom.
    lien=liens_course(cache,engagement,c,capture,repertoire_avis=True).get(numero,{})
    cid=str(lien.get("course") or "")
    if not (str(lien.get("id"))==gid and cid.isdigit()
            and nom_geny_concordant(p["nom"],lien) and nom_geny_concordant(p["nom"],geny)):
        return "LIAISON_NON_VERIFIEE"
    if all(x in champs_combines(cache,engagement,numero,p,depart,maintenant) for x in COLONNES):
        return "DEJA_COMPLET"
    avis, structure = extraire_engagement(html, identifiant=gid, course_id=cid,
                                         jour=jour, code=code, hippodrome=c["hippodrome"],
                                         numero=numero, nom=geny["nom"])
    # TRACE_DIAGNOSTIC_GENY : résultat du même lecteur que W01, sans nouvel appel.
    print('AVIS_REEMPLOI_LECTURE', engagement, numero,
          'structure' if structure else 'cartouche',
          'statut', bool((avis or {}).get(COLONNES[0])),
          'commentaire', bool((avis or {}).get(COLONNES[1])), flush=True)
    if avis is None:return "FICHE_NON_INTERPRETABLE"
    if not avis:return "PAS_D_AVIS_PRESENT"
    # Séparer les écritures des deux producteurs ; ne pas écraser un avis W01 par une valeur vide.
    ajout=enregistrer(cache,engagement,numero,p,avis,source,capture,
                      structure=False,dossier=DOSSIER_REEMPLOI)
    return "AVIS_REUTILISE" if ajout else "DEJA_REUTILISE"

def champs_combines(cache, engagement, numero, partant, depart, maintenant):
    """Même lecture pour tous les lecteurs, champ par champ; jamais de valeur vide."""
    result={}
    stamps={}
    for dossier in (DOSSIER,DOSSIER_REEMPLOI):
        try:
            doc=lire(Path(cache)/dossier/f"{engagement}_{numero}.json")
        except (OSError, ValueError):
            if dossier == DOSSIER_REEMPLOI:
                # Le réemploi est facultatif; ignorer un fichier auxiliaire invalide.
                continue
            raise
        if not isinstance(doc,dict) or not doc or nom_normalise(doc.get("cheval"))!=nom_normalise(partant.get("nom")):
            continue
        if partant.get("id_pmu") and ((dossier==DOSSIER_REEMPLOI and doc.get("id_pmu")!=partant["id_pmu"]) or (doc.get("id_pmu") and doc["id_pmu"]!=partant["id_pmu"])):
            continue
        for col in COLONNES:
            val=doc.get(col)
            preuves=doc.get("preuves") or {}
            preuve=preuves.get(col,{}) if isinstance(preuves,dict) else {}
            stamp=instant((preuve.get("capture_utc") if isinstance(preuve,dict) else None) or doc.get("capture_utc"))
            if not (stamp and stamp<depart and stamp<=maintenant and isinstance(val,str) and val.strip()):
                continue
            if col==COLONNES[0] and val not in STATUTS:continue
            if col not in stamps or stamp>stamps[col]:
                stamps[col]=stamp; result[col]=val
    return result
