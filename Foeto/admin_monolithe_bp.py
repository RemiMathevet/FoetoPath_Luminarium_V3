"""FoetoPath — import des JSON exportés par les modules du Monolithe (Hub_HTML).

POST /admin/api/monolithe/import, un fichier par requête (champ « fichier »),
réservé aux rôles admin et admin_centre. Le JSON brut est gardé dans
module_data sous « monolithe_<module> », clichés écrits sur disque et base64
retiré. Ce que Luminarium sait lire est recopié dans ses propres modules :

  administratif       → fiche du cas, atcd_maternels, atcd_obstetricaux,
                        grossesse_en_cours, examens_prenataux
  biometrie_clinique  → macro_frais (terme, sexe, biometries)
  examen_clinique     → macro_frais.maceration (grade de Maroun)
  autopsie            → masses d'organes de macro_autopsie
  neuropath           → biometries de neuropath
  radio               → radio (même forme, squelette remonté d'un niveau)

  macro_placenta      → base PLACENTA (placenta.db), au format de la PWA
                        placenta : macro_frais + tranches_section, clichés
                        enregistrés dans placenta_photos

Le reste de l'examen clinique, de l'autopsie et de la neuropathologie
(constatations étape par étape) n'a pas d'équivalent champ à champ dans
Luminarium : il reste lisible dans monolithe_<module>.

Page /admin/monolithe : aperçu des fichiers (POST /api/monolithe/apercu),
confirmation, puis import un fichier à la fois avec progression.

examiner() compare chaque fichier aux autres exports du lot et à ce qui est en
base : doublon, avancée, révision, export plus ancien, autre pièce (aucun cliché
commun) ; elle retient aussi les numéros douteux (nom de fichier ≠ numéro interne).
La version remplacée reste dans monolithe_<module>_precedents, ses clichés dans
photos/remplacees/. Même examen en ligne de commande : importer_jsons.py.
"""

import base64
import copy
import json
import re

import requests
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request, session

import db
import placenta_db as pdb
from auth_bp import role_required
from utils.file_ops import save_keeping_previous

admin_monolithe_bp = Blueprint("admin_monolithe", __name__)

MODULES = {"administratif", "examen_clinique", "biometrie_clinique", "radio",
           "autopsie", "neuropath", "macro_placenta", "micro"}
PLACENTA = {"macro_placenta"}   # le reste va dans la base fœtus
# Même règle que le Monolithe : le numéro devient un nom de répertoire.
NUMERO_OK = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _iso(d):
    """{annee, mois, jour} du Monolithe → 'AAAA-MM-JJ' (date incomplète → None)."""
    if isinstance(d, dict) and d.get("annee") and d.get("mois") and d.get("jour"):
        return f"{d['annee']:04d}-{d['mois']:02d}-{d['jour']:02d}"
    return None


def _oui(v):
    return v is True or str(v).strip().lower() in ("true", "oui", "1")


def _sans_vides(d):
    return {k: v for k, v in d.items() if v not in (None, "")}


def _fusionner(case_id, module, ajout):
    """Recopie les clés de `ajout` dans le module Luminarium sans écraser le reste."""
    data = db.get_module_data(case_id, module) or {}
    avant = copy.deepcopy(data)
    for k, v in ajout.items():
        if isinstance(v, dict) and isinstance(data.get(k), dict):
            data[k].update(v)
        else:
            data[k] = v
    if any(not _vide(c["avant"]) for c in comparer(avant, data)["champs"]):
        _empiler(db, case_id, module, avant)
    db.save_module_data(case_id, module, data)


def _champs(d):
    """Champs de toutes les étapes (autopsie, neuropath) indexés par id."""
    return {c["id"]: c for e in d.get("etapes") or [] for c in e.get("champs") or []
            if isinstance(c, dict) and "id" in c}


def _extraire_cliches(noeud, dossier_photos, prefixe, ecrits=None):
    """Écrit chaque cliché base64 sur disque et remplace le base64 par le nom du
    fichier. Retourne [(clé, chemin, libellé)]."""
    ecrits = [] if ecrits is None else ecrits
    if isinstance(noeud, list):
        for x in noeud:
            _extraire_cliches(x, dossier_photos, prefixe, ecrits)
        return ecrits
    if not isinstance(noeud, dict):
        return ecrits
    b64 = noeud.get("data_base64")
    if isinstance(b64, str) and b64:
        cle = re.sub(r"[^A-Za-z0-9._-]", "_", str(noeud.get("key") or f"cliche{len(ecrits) + 1}"))
        ext = ".png" if "png" in str(noeud.get("type")) else ".jpg"
        dossier_photos.mkdir(parents=True, exist_ok=True)
        chemin = dossier_photos / f"{prefixe}_{cle}{ext}"
        octets = base64.b64decode(b64.split(",", 1)[-1])
        save_keeping_previous(chemin, lambda f: Path(f).write_bytes(octets))
        noeud["data_base64"] = None
        noeud["fichier"] = chemin.name
        ecrits.append((cle, chemin, noeud.get("label") or ""))
    for v in noeud.values():
        if isinstance(v, (dict, list)):
            _extraire_cliches(v, dossier_photos, prefixe, ecrits)
    return ecrits


# ── Correspondances module par module ──────────────────────────────────────

def _fiche_cas(d):
    ide, cir, iss = d.get("identite") or {}, d.get("circuit") or {}, d.get("issue") or {}
    sa, j = iss.get("terme_sa"), iss.get("terme_j")
    return _sans_vides({
        "nom_mere": ide.get("nom_mere"), "prenom_mere": ide.get("prenom_mere"),
        "nom_naissance_mere": ide.get("nom_naiss"), "prenom_foetus": ide.get("prenom_foetus"),
        "ipp": ide.get("ipp"), "ipp_fetus": ide.get("ipp_fetus"), "ins": ide.get("ins"),
        "opposition": ide.get("opposition"), "case_id_externe": ide.get("id_ext"),
        "ddn_mere": _iso(ide.get("ddn_mere")),
        "sexe": iss.get("sexe"), "type_issue": iss.get("type_issue"),
        "terme_issue": f"{sa}+{j or 0}" if sa is not None else None,
        "indication_examen": iss.get("indication"),
        "service_demandeur": cir.get("service"), "ville_maternite": cir.get("ville_maternite"),
        "ddn_foetus": _iso(cir.get("date_naissance")), "date_deces": _iso(cir.get("date_deces")),
    })


def _administratif(case_id, d):
    am, ao = d.get("atcd_mat") or {}, d.get("atcd_obs") or {}
    gr, pn = d.get("grossesse") or {}, d.get("prenatal") or {}
    fdr = am.get("fdr") or {}
    _fusionner(case_id, "atcd_maternels", {
        "profession_mere": am.get("profession_mere"),
        "gestite": ao.get("gestite"), "parite": ao.get("parite"),
        "groupe_sanguin": am.get("groupe_sanguin"), "rhesus": am.get("rhesus"),
        "fdr_hta": bool(fdr.get("hta")), "fdr_diabete": bool(fdr.get("diabete")),
        "fdr_tabac": bool(fdr.get("tabac")), "fdr_alcool": bool(fdr.get("alcool")),
        "fdr_consanguinite": _oui(am.get("consanguinite")),
        "atcd_medicaux": am.get("atcd_medicaux"), "traitements": am.get("traitements"),
    })
    _fusionner(case_id, "grossesse_en_cours", {
        "mode_conception": gr.get("mode_conception"), "amp_type": gr.get("amp_type"),
        "ddg": _iso(gr.get("ddg")), "risque_t21": gr.get("risque_t21"),
        "bhcg": gr.get("bhcg"), "pappa": gr.get("pappa"), "lcc": gr.get("lcc"),
        "cn": gr.get("cn"), "lieu_suivi": gr.get("lieu_suivi"),
        "histoire_clinique": gr.get("histoire_clinique"),
    })
    _fusionner(case_id, "examens_prenataux", {
        **{f"echo_t{i}_status": pn.get(f"echo_t{i}") for i in (1, 2, 3)},
        **{f"echo_t{i}_details": pn.get(f"echo_t{i}_details") for i in (1, 2, 3)},
        "anomalies_suspectees": pn.get("autres_examens"),
    })
    lignes = [{"date": _iso(g.get("date_fin")), "issue": f.get("issue"),
               "terme_accouchement": f.get("terme"), "voie_accouchement": g.get("voie"),
               "sexe": f.get("sexe"), "percentile_audipog": f.get("percentile")}
              for g in ao.get("grossesses") or [] for f in g.get("foetus") or [{}]]
    if lignes:
        db.save_module_data(case_id, "atcd_obstetricaux", lignes)


def _biometrie_clinique(case_id, d):
    _fusionner(case_id, "macro_frais", _sans_vides({
        "type": "macro_frais", "etat": "Frais", "terme": d.get("terme"),
        "sexe": d.get("sexe"), "biometries": _sans_vides(d.get("mesures") or {}),
    }))


def _examen_clinique(case_id, d):
    ret = d.get("retention") or {}
    if ret.get("maroun") is None:
        return
    # Genest : le Monolithe donne un palier de durée, Luminarium des critères
    # cochés. Aucun critère n'est inventé : le palier va dans genest_palier.
    _fusionner(case_id, "macro_frais", {"type": "macro_frais", "etat": "Frais", "maceration": {
        "maroun_score": ret["maroun"],
        "genest_palier": ret.get("genest_libelle"), "genest_h": ret.get("genest_h")}})


# id de champ Monolithe → chemin dans macro_autopsie (pair : chemin des masses _d/_g)
_MASSES = {
    "thymus_masse": ("thorax", "thymus"), "coeur_masse": ("coeur",),
    "foie_masse": ("digestif", "foie"), "rate_masse": ("digestif", "rate"),
    "pancreas_masse": ("digestif", "pancreas"),
}
_MASSES_PAIRES = {
    "poumons_masse": ("poumons",), "reins_masse": ("retroperitoine", "reins"),
    "surrenales_masse": ("retroperitoine", "surrenales"),
}


def _poser(racine, chemin, valeurs):
    noeud = racine
    for k in chemin:
        noeud = noeud.setdefault(k, {})
    noeud.update(valeurs)


def _autopsie(case_id, d):
    ch, ajout = _champs(d), {}
    for cid, chemin in _MASSES.items():
        g = (ch.get(cid) or {}).get("grammes")
        if g is not None:
            _poser(ajout, chemin, {"masse": g})
    for cid, chemin in _MASSES_PAIRES.items():
        c = ch.get(cid) or {}
        _poser(ajout, chemin, _sans_vides({"masse_d": c.get("droite"), "masse_g": c.get("gauche")}))
    g = (ch.get("cerveau_masse") or {}).get("grammes")
    if g is not None:
        ajout["neuro"] = {"masse_cerveau": g}
    ajout = {k: v for k, v in ajout.items() if v}
    if ajout:
        _fusionner(case_id, "macro_autopsie", {"type": "macro_autopsie", **ajout})


_NEURO = {"masse_enc": "masse_encephale", "masse_cerv": "masse_cervelet",
          "DOFD": "DOFD", "DOFG": "DOFG", "DT": "DT", "DTC": "DTC", "CC": "CC"}


def _neuropath(case_id, d):
    ch = _champs(d)
    bio = _sans_vides({lumi: (ch.get(mono) or {}).get("valeur") for mono, lumi in _NEURO.items()})
    ajout = {"type": "neuropath", "sa": str(d.get("terme_sa") or "")}
    if bio:
        ajout["biometries"] = bio
    oeil = {f"oeil{n}": _sans_vides({k: (ch.get(f"oeil_{c}_{k}") or {}).get("valeur")
                                       for k in ("dt", "dap", "dc")})
            for n, c in ((1, "d"), (2, "g"))}
    if any(oeil.values()):
        ajout["oculaire"] = oeil
    _fusionner(case_id, "neuropath", ajout)


def _radio(case_id, d):
    ajout = {"type": "radio", **(d.get("squelette") or {})}
    for k in ("terme", "biometries", "scores_staturaux", "maturation_osseuse", "remarques"):
        if d.get(k) is not None:
            ajout[k] = d[k]
    ajout["hpo_codes"] = d.get("hpo") or []
    _fusionner(case_id, "radio", ajout)


RECOPIE = {"administratif": _administratif, "biometrie_clinique": _biometrie_clinique,
           "examen_clinique": _examen_clinique, "autopsie": _autopsie,
           "neuropath": _neuropath, "radio": _radio}


# ── Comparaison des exports ────────────────────────────────────────────────

_HORS_COMPARAISON = {"exported_at", "module_version", "schema_version", "trame_attendue", "photos", "dictees"}


def _vide(x):      # 0 est une valeur ; une case décochée est un vide
    return x is None or x is False or x in ("", [], {})


def _feuilles(noeud, chemin=""):
    """{chemin: valeur} des champs saisis. Une liste d'objets est indexée par son
    identifiant, pas par son rang ; une liste de valeurs simples est une valeur."""
    if isinstance(noeud, dict):
        sortie = {}
        for k, v in noeud.items():
            if not (chemin == "" and (k in _HORS_COMPARAISON or k.startswith("_"))):
                sortie.update(_feuilles(v, f"{chemin}.{k}" if chemin else k))
        return sortie
    if isinstance(noeud, list) and any(isinstance(x, dict) for x in noeud):
        sortie = {}
        for i, x in enumerate(noeud):
            ident = i
            if isinstance(x, dict):
                ident = next((x[k] for k in ("id", "key", "hpo_id", "groupe", "lesion") if x.get(k)), i)
            sortie.update(_feuilles(x, f"{chemin}[{ident}]"))
        return sortie
    return {chemin: noeud}


def _cliches(d):
    return {p["key"]: (p.get("bytes"), p.get("addedAt")) for p in d.get("photos") or []
            if isinstance(p, dict) and p.get("key")}


def _clips(d):
    return {c["id"]: c.get("bytes") for c in d.get("dictees") or [] if isinstance(c, dict) and c.get("id")}


def comparer(ancien, nouveau):
    """Deux exports du même dossier et du même module → {etat, champs, cliches}.

    identique    rien d'autre que la date d'export
    avancee      le nouveau n'ajoute que des champs ou des clichés
    incomplet    le nouveau ne fait qu'en perdre
    revision     des valeurs changent
    autre_piece  aucun cliché commun n'est le même : autre pièce, ou macro refaite
    """
    a, b = _feuilles(ancien), _feuilles(nouveau)
    champs, sens = [], set()
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        if x == y or (_vide(x) and _vide(y)):
            continue
        sens.add("+" if _vide(x) else "-" if _vide(y) else "~")
        champs.append({"champ": k, "avant": x, "apres": y})
    ca, cb = _cliches(ancien), _cliches(nouveau)
    communs = set(ca) & set(cb)
    changes = sorted(k for k in communs if ca[k] != cb[k])
    cliches = {"ajoutes": sorted(set(cb) - set(ca)), "retires": sorted(set(ca) - set(cb)),
               "remplaces": changes}
    sens |= ({"+"} if cliches["ajoutes"] else set()) | ({"-"} if cliches["retires"] else set()) \
        | ({"~"} if changes else set())
    da, db_ = _clips(ancien), _clips(nouveau)   # dictées : comme les clichés, par leur id
    dictees = {"ajoutees": sorted(set(db_) - set(da)), "retirees": sorted(set(da) - set(db_))}
    sens |= ({"+"} if dictees["ajoutees"] else set()) | ({"-"} if dictees["retirees"] else set())
    if len(communs) >= 2 and len(changes) == len(communs):
        etat = "autre_piece"
    else:
        etat = {frozenset(): "identique", frozenset("+"): "avancee",
                frozenset("-"): "incomplet"}.get(frozenset(sens), "revision")
    return {"etat": etat, "champs": champs, "cliches": cliches, "dictees": dictees}


def ecarts_saisie(case_id, contenu):
    """Ce que l'import du placenta changerait ou perdrait de la saisie Luminarium (PWA, hub),
    qu'elle vienne ou non d'un import. Les ajouts ne comptent pas."""
    prets = {p["key"] for p in contenu.get("photos") or [] if isinstance(p, dict) and p.get("key")}
    sortie = []
    contenu = _appliquer_dictees(contenu, _textes_connus(case_id))   # texte dicté déjà importé : pas un écart
    for nom, neuf in zip(("macro_frais", "tranches_section"), _placenta_pwa(contenu, prets)):
        actuel = pdb.get_module_data(case_id, nom) or {}
        for c in comparer({**actuel, "timestamp": None, "commentaire": None},
                          {**neuf, "timestamp": None, "commentaire": None})["champs"]:
            # Les clichés ne sont jamais retirés par l'import : seul leur témoin change.
            if not _vide(c["avant"]) and not re.search(r"captured$|^photos|photo_key$", c["champ"]):
                sortie.append({**c, "champ": f"{nom}.{c['champ']}"})
    return sortie


def dossier_du_nom(nom, module):
    """« 25P0001_autopsie (1).json » → « 25P0001 » ; None si le nom n'est pas au format."""
    nom = re.sub(r"^\d{8}-\d{6}_", "", nom or "")
    avant, sep, _ = nom.partition(f"_{module}")
    return avant.strip().upper() if sep and NUMERO_OK.match(avant.strip()) else None


def _racine(dossier):
    return re.sub(r"[._-]", "", dossier)


def _base(module):
    return pdb if module in PLACENTA else db


def examiner(lot):
    """lot : [{nom, dossier, module, exported_at, contenu (sans base64), choix}] — choix est le
    numéro retenu par l'utilisateur. Renvoie une ligne par fichier, dans le même ordre, avec
    conseil : importer, ignorer (rien à reprendre) ou choisir (à trancher avant d'importer)."""
    lignes = []
    for f in lot:
        module = f.get("module")
        interne = str(f.get("dossier") or "").strip().upper()
        choix = str(f.get("choix") or "").strip().upper()
        ligne = {"nom": f.get("nom"), "module": module, "interne": interne,
                 "dossier": choix or interne, "exported_at": f.get("exported_at") or "",
                 "choisi": bool(choix), "alertes": [], "candidats": []}
        ligne["erreur"] = _verifier(module, ligne["dossier"])
        lignes.append(ligne)

    valides = [l for l in lignes if not l["erreur"]]
    connus = {l["dossier"] for l in valides} | {c["numero_dossier"].upper()
                                                for b in (db, pdb) for c in b.list_cases()}
    for l in valides:
        if l["choisi"]:
            continue
        du_nom = dossier_du_nom(l["nom"], l["module"])
        if du_nom and du_nom != l["interne"]:
            l["alertes"].append(f"le nom du fichier dit {du_nom}, le contenu dit {l['interne']}")
            l["candidats"] += [du_nom, l["interne"]]
        proches = sorted(c for c in connus if c != l["dossier"] and _racine(c) == _racine(l["dossier"]))
        if proches:
            l["alertes"].append(f"numéro voisin : {', '.join(proches)}")
            l["candidats"] += [l["interne"], *proches]
        if not re.match(r"^\d{2}[A-Z]\d+", l["dossier"]):
            l["alertes"].append("ce n'est pas un numéro de dossier")
            l["candidats"].append(l["interne"])
        l["candidats"] = list(dict.fromkeys(l["candidats"]))

    contenus = {id(l): f.get("contenu") or {} for l, f in zip(lignes, lot)}
    for l in valides:
        base, cle = _base(l["module"]), f"monolithe_{l['module']}"
        cas = base.get_case_by_numero(l["dossier"])
        prec = base.get_module_data(cas["id"], cle) if cas else None
        l.update(base_cible="placenta" if l["module"] in PLACENTA else "foetus", cas_existant=bool(cas),
                 deja_importe=prec.get("exported_at") if prec else None,
                 diff_base=comparer(prec, contenus[id(l)]) if prec else None, diff_lot=None, suivant=None)
        l["pertes"] = (ecarts_saisie(cas["id"], contenus[id(l)])
                       if cas and l["module"] in PLACENTA and contenus[id(l)] else [])
        # Le numéro en litige ne compte pas pour un doublon : on ne sait pas encore à qui il est.
        if not l["candidats"]:
            freres = sorted((x for x in valides if (x["dossier"], x["module"]) == (l["dossier"], l["module"])
                             and not x["candidats"]), key=lambda x: x["exported_at"])
            i = next(n for n, x in enumerate(freres) if x is l)
            if i:
                l["diff_lot"] = {"avec": freres[i - 1]["nom"],
                                 **comparer(contenus[id(freres[i - 1])], contenus[id(l)])}
            if i + 1 < len(freres):
                l["suivant"] = freres[i + 1]["nom"]
    for l in valides:
        l["conseil"] = _conseil(l)
    return lignes


def _conseil(l):
    if l["candidats"]:
        return "choisir"
    if l["suivant"]:
        return "ignorer"             # un export plus récent du même module est dans le lot
    d = l["diff_base"]
    if d:
        if d["etat"] == "identique":
            return "ignorer"
        if l["exported_at"] < (l["deja_importe"] or ""):
            l["alertes"].append("plus ancien que l'import déjà en base")
            return "choisir"
        if d["etat"] in ("autre_piece", "incomplet"):
            return "choisir"
    if l["pertes"]:
        l["alertes"].append(f"changerait {len(l['pertes'])} champ(s) saisis dans Luminarium")
        return "choisir"
    if l["diff_lot"] and l["diff_lot"]["etat"] in ("autre_piece", "incomplet"):
        return "choisir"
    return "importer"


def _archiver_precedent(base, case_id, module, d):
    """Garde la version que l'import remplace (JSON sans base64), si elle diffère."""
    prec = base.get_module_data(case_id, f"monolithe_{module}")
    if prec and comparer(prec, d)["etat"] != "identique":
        _empiler(base, case_id, f"monolithe_{module}", prec)


def _empiler(base, case_id, module, prec):
    cle = f"{module}_precedents"
    base.save_module_data(case_id, cle, (base.get_module_data(case_id, cle) or []) + [prec])


# ── Placenta : vers placenta.db, au format de la PWA placenta ──────────────

def _placenta_pwa(d, photos):
    """macro_placenta du Monolithe → (macro_frais, tranches_section) de la PWA.
    Les clés de champs et de clichés du Monolithe reprennent déjà celles de la PWA."""
    ch = {k: v for s in d.get("sections") or [] for k, v in (s.get("champs") or {}).items()}
    part = ch.get("cordon_particularites") or []
    commun = {"dossier": d["dossier"], "timestamp": d.get("exported_at")}
    macro = {**commun, "type": "macro_frais",
             "terme": {"sa": ch.get("terme_sa"), "jours": ch.get("terme_jours") or 0,
                       "source": ch.get("terme_source")},
             "foetus": {"masse_g": ch.get("masse_foetale"), "sexe": ch.get("sexe"),
                        "indication_terme": ch.get("indication"),
                        "indication_autre": ch.get("indication_detail"),
                        **{k: ch.get(k) for k in ("apgar_1", "apgar_5", "apgar_10")}},
             "biometrie": {"grand_axe_cm": ch.get("grand_axe"), "petit_axe_cm": ch.get("petit_axe"),
                           "epaisseur_cm": ch.get("epaisseur"), "masse_paree_g": ch.get("masse")},
             "forme": ch.get("forme"), "completude": ch.get("completude") or [],
             "plaque_choriale": {"etats": ch.get("etat_choriale") or [],
                                 "remarques": ch.get("remarques_choriale")},
             "plaque_basale": {"etats": ch.get("etat_basale") or [],
                               "remarques": ch.get("remarques_basale")},
             "cordon": {"insertion": ch.get("cordon_insertion"),
                        "longueur_cm": ch.get("cordon_longueur"),
                        "spiralisation": ch.get("cordon_spiralisation"),
                        "palmure_amniotique": "Palmure amniotique" in part,
                        "striction": "Striction" in part, "particularites": part,
                        "remarques": ch.get("remarques_cordon")},
             "membranes": {"insertion": ch.get("membranes_insertion"),
                           "marginee_pct": ch.get("membranes_marginee_pct"),
                           "aspect": ch.get("membranes_aspect"),
                           "remarques": ch.get("remarques_membranes")}}
    tranches = {**commun, "type": "tranches_section",
                "vue_ensemble": {"photo_key": "tranches_vue_ensemble",
                                 "captured": "tranches_vue_ensemble" in photos},
                "tranche_groups": [{"group": t.get("groupe"),
                                    "photos": [{"key": k, "captured": k in photos}
                                               for k in t.get("photos") or []]}
                                   for t in d.get("tranches") or []],
                "lesions": [{**l, "photo_captured": l.get("photo_key") in photos}
                            for l in d.get("lesions") or []],
                "commentaire": ch.get("remarques_tranches")}
    return macro, tranches


_EXT_AUDIO = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/mpeg": ".mp3",
              "audio/x-m4a": ".m4a", "audio/aac": ".aac", "audio/3gpp": ".3gp", "audio/amr": ".amr"}
# audio/x-m4a : enregistreur Samsung (repli natif du Monolithe 1.2.1 quand Chrome refuse le micro)


def _transcrire_dictees(clips, dossier, module):
    """Clips enregistrés hors ligne par le Monolithe → service de dictée → {id du clip: texte fusionné}.
    À l'import rien ne presse : on attend la 2e écoute, et le champ reçoit la fusion Whisper + Omni
    départagée par les CR ; les ⟨whisper / omni⟩ restants vont tels quels au CR, Rémi tranche à la relecture.
    Tous les clips sont déposés d'abord : Whisper et Omni travaillent en chaîne pendant qu'on attend.
    Le service dédoublonne par id : un import rejoué ne retranscrit pas. Service absent = exception, donc
    import refusé avant toute écriture : le JSON reste à sa place, à réimporter."""
    import base64
    import requests
    url = db.get_setting("dictee_url", "http://127.0.0.1:5092")
    deposes = []
    for c in clips:
        type_ = (c.get("type") or "audio/webm").split(";")[0]
        r = requests.post(f"{url}/clip", timeout=60,
                          data={"source": "monolithe", "ref": dossier, "module": module, "champ": c.get("champ") or "",
                                "ext_id": c.get("id") or "", "created_at": c.get("addedAt") or ""},
                          files={"audio": ("clip" + _EXT_AUDIO.get(type_, ".webm"),
                                           base64.b64decode(c["data_base64"]), type_)})
        r.raise_for_status()
        deposes.append((c.get("id"), r.json()["id"]))
    textes = {}
    for ext_id, cid in deposes:
        r = requests.get(f"{url}/clip/{cid}", params={"attendre": "fini", "delai": 300}, timeout=310)
        r.raise_for_status()
        j = r.json()
        textes[ext_id] = (j.get("fusion") or j.get("texte_whisper") or "").strip()
    return textes


def _appliquer_dictees(d, textes):
    """Copie de d où le texte de chaque clip s'ajoute à la fin de son champ (lesion_<n> = description de la
    lésion n). Un champ inconnu garde son texte dans dictees.db seulement."""
    import copy
    d = copy.deepcopy(d)
    champs = {k: s["champs"] for s in d.get("sections") or [] for k in (s.get("champs") or {})}
    lesions = {f"lesion_{l.get('lesion')}": l for l in d.get("lesions") or []}
    for c in d.pop("dictees", None) or []:
        texte, champ = textes.get(c.get("id")) or "", c.get("champ")
        porteur, cle = (lesions[champ], "description") if champ in lesions else (champs.get(champ), champ)
        if texte and porteur is not None and texte not in (porteur.get(cle) or ""):
            porteur[cle] = f"{(porteur.get(cle) or '').strip()} {texte}".strip()
    return d


def _textes_connus(case_id):
    """{id du clip: texte} déjà transcrits pour ce cas (gardés sans le son dans le document importé)."""
    doc = pdb.get_module_data(case_id, "monolithe_macro_placenta") or {}
    return {c.get("id"): c.get("texte") or "" for c in doc.get("dictees") or [] if isinstance(c, dict)}


def _garder_clips(clips, dossier_sons):
    """Sons des clips non transcrits, rangés dans le dossier du cas : {id: {"fichier": chemin}}."""
    sortie = {}
    for c in clips:
        type_ = (c.get("type") or "audio/webm").split(";")[0]
        f = dossier_sons / (re.sub(r"[^\w.-]", "_", c.get("id") or "clip") + _EXT_AUDIO.get(type_, ".webm"))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(base64.b64decode(c["data_base64"]))
        sortie[c.get("id")] = {"fichier": str(f)}
    return sortie


_CHAMP_CAS = {"remarques_choriale": "plaque_choriale", "remarques_basale": "plaque_basale",
              "remarques_cordon": "cordon", "remarques_membranes": "membranes"}


def _ajouter(cible, cle, texte):
    avant = (cible.get(cle) or "").strip()
    if texte and texte not in avant:
        cible[cle] = f"{avant} {texte}".strip()


def _ajouter_texte_tardif(case_id, champ, texte, user):
    """Texte d'un clip transcrit après l'import : ajouté au champ vivant du cas (fiche placenta, que
    le hub modifie aussi, et copie PWA), jamais en réécrivant le reste. False si le champ est inconnu."""
    cas, macro = pdb.get_case(case_id) or {}, pdb.get_module_data(case_id, "macro_frais") or {}
    if champ in _CHAMP_CAS or champ == "indication_detail":
        if champ == "indication_detail":
            fiche = {"indication_terme": cas.get("indication_terme") or ""}
            _ajouter(fiche, "indication_terme", texte)
            _ajouter(macro.setdefault("foetus", {}), "indication_autre", texte)
        else:
            bloc = dict(cas.get(_CHAMP_CAS[champ]) or {})
            _ajouter(bloc, "remarques", texte)
            fiche = {_CHAMP_CAS[champ]: bloc}
            _ajouter(macro.setdefault(_CHAMP_CAS[champ], {}), "remarques", texte)
        pdb.update_case(case_id, fiche, user=user)
        pdb.save_module_data(case_id, "macro_frais", macro, user=user)
        return True
    tr = pdb.get_module_data(case_id, "tranches_section") or {}
    m = re.fullmatch(r"lesion_(\d+)", champ or "")
    if champ == "remarques_tranches":
        _ajouter(tr, "commentaire", texte)
    elif m and any(str(l.get("lesion")) == m[1] for l in tr.get("lesions") or []):
        for l in tr["lesions"]:
            if str(l.get("lesion")) == m[1]:
                _ajouter(l, "description", texte)
    else:
        return False
    pdb.save_module_data(case_id, "tranches_section", tr, user=user)
    return True


def rattraper_dictees(user="litanicus"):
    """Clips importés pendant une absence de Litanicus : transcrits s'il répond, texte ajouté au champ.
    Appelé à chaque import (et par importer_jsons.py --dictees). Rend le nombre de clips rattrapés."""
    from db_core import connect
    with connect(pdb.get_db_path()) as con:
        lignes = con.execute("""SELECT case_id FROM placenta_modules WHERE module_name='monolithe_macro_placenta'
                                 AND data_json LIKE '%"fichier"%'""").fetchall()
    n = 0
    for (case_id,) in lignes:
        doc = pdb.get_module_data(case_id, "monolithe_macro_placenta") or {}
        attente = [c for c in doc.get("dictees") or [] if c.get("texte") is None and c.get("fichier")
                   and Path(c["fichier"]).is_file()]
        if not attente:
            continue
        try:
            textes = _transcrire_dictees(
                [{**c, "data_base64": base64.b64encode(Path(c["fichier"]).read_bytes()).decode()} for c in attente],
                doc.get("dossier") or "", "macro_placenta")
        except requests.RequestException:
            return n            # toujours absent : on réessaiera au prochain import
        for c in attente:
            texte = textes.get(c.get("id"))
            if texte is None:
                continue
            _ajouter_texte_tardif(case_id, c.get("champ"), texte, user)
            c["texte"] = texte
            n += 1
        pdb.save_module_data(case_id, "monolithe_macro_placenta", doc, user=user)
    return n


def _importer_placenta(d, dossier, user):
    from placenta_bp import _data_root
    photos_dir = _data_root() / "Placentas" / dossier / "photos"
    clips = d.get("dictees") or []
    try:
        textes = _transcrire_dictees(clips, dossier, "macro_placenta") if clips else {}
    except requests.RequestException:
        textes = {}   # Litanicus absent : le JSON s'importe, les clips attendent (rattraper_dictees)
    dt = _appliquer_dictees(d, textes)   # le texte dicté va dans les modules PWA, donc dans le CR
    if clips:   # le document gardé reste l'export, sans le son (dictees.db, ou le dossier du cas s'il attend)
        attente = _garder_clips([c for c in clips if c.get("id") not in textes],
                                _data_root() / "Placentas" / dossier / "dictees")
        d = {**d, "dictees": [{**{k: v for k, v in c.items() if k != "data_base64"},
                               "texte": textes.get(c.get("id")), **attente.get(c.get("id"), {})}
                              for c in clips]}
    ecrits = _extraire_cliches(d, photos_dir, dossier)   # {dossier}_{clé}, comme la PWA
    macro, tranches = _placenta_pwa(dt, {cle for cle, _, _ in ecrits})
    existant = pdb.get_case_by_numero(dossier)
    if existant:   # le commentaire se saisit dans le hub : ne pas l'effacer
        for nom, mod in (("macro_frais", macro), ("tranches_section", tranches)):
            prev = pdb.get_module_data(existant["id"], nom) or {}
            if prev and comparer({**prev, "timestamp": None}, {**mod, "timestamp": None})["etat"] != "identique":
                _empiler(pdb, existant["id"], nom, prev)
            if prev.get("commentaire") and not mod.get("commentaire"):
                mod["commentaire"] = prev["commentaire"]
    case_id = pdb.import_from_macro_frais_json(macro, user=user)
    pdb.save_module_data(case_id, "tranches_section", tranches, user=user)
    _archiver_precedent(pdb, case_id, "macro_placenta", d)
    pdb.save_module_data(case_id, "monolithe_macro_placenta", d, user=user)
    for cle, chemin, libelle in ecrits:
        module = "tranches_section" if cle.startswith(("tr_", "lesion_", "tranches_")) else "macro_frais"
        pdb.save_photo(case_id, cle, chemin.name, label=libelle, module=module,
                       file_path=str(chemin), size_bytes=chemin.stat().st_size, user=user)
    if ecrits:
        pdb.update_case(case_id, {"dossier_photos_path": str(photos_dir)}, user=user)
        from placenta_bp import signaler_veille_macro
        signaler_veille_macro(dossier)     # mesures des plaques, comme après la PWA
    return case_id, existant is None, len(ecrits)


def _importer_foetus(d, dossier, module, user):
    fiche = _fiche_cas(d) if module == "administratif" else {}
    existant = db.get_case_by_numero(dossier)
    if existant:
        case_id = existant["id"]
        db.update_case(case_id, {**fiche, "modified_by": user})
    else:
        if module == "biometrie_clinique":
            t = d.get("terme") or {}
            fiche = _sans_vides({"sexe": d.get("sexe"),
                                 "terme_issue": f"{t['sa']}+{t.get('jours') or 0}" if t.get("sa") else None})
        case_id = db.create_case({**fiche, "numero_dossier": dossier,
                                  "created_by": user, "modified_by": user})

    data_root = db.get_setting("data_root")
    base = (Path(data_root) / "Foetus" / dossier if data_root
            else Path(existant["dossier_macro_path"]) if existant and existant.get("dossier_macro_path")
            else db.get_db_path().parent / "Foetus" / dossier)
    ecrits = _extraire_cliches(d, base / "photos", f"{dossier}_{module}")

    _archiver_precedent(db, case_id, module, d)
    db.save_module_data(case_id, f"monolithe_{module}", d)
    if module in RECOPIE:
        RECOPIE[module](case_id, d)
    if ecrits:
        db.update_case(case_id, {"dossier_macro_path": str(base)})
    return case_id, existant is None, len(ecrits)


def importer(d, dossier, module, user):
    rattraper_dictees()     # Litanicus revenu : les clips d'imports précédents d'abord
    if module in PLACENTA:
        return _importer_placenta(d, dossier, user)
    return _importer_foetus(d, dossier, module, user)


def _verifier(module, dossier):
    """Message d'erreur, ou None si le fichier est importable."""
    if module not in MODULES:
        return f"pas un export du Monolithe (module « {module} »)"
    if not NUMERO_OK.match(dossier):
        return f"numéro de dossier invalide « {dossier} »"
    return None


@admin_monolithe_bp.route("/monolithe")
@role_required("admin", "admin_centre")
def page_monolithe():
    return render_template("monolithe_import.html")


@admin_monolithe_bp.route("/api/monolithe/apercu", methods=["POST"])
@role_required("admin", "admin_centre")
def api_monolithe_apercu():
    """Examen du lot, sans rien écrire : voir examiner()."""
    return jsonify({"fichiers": examiner((request.get_json(silent=True) or {}).get("fichiers") or [])})


@admin_monolithe_bp.route("/api/monolithe/import", methods=["POST"])
@role_required("admin", "admin_centre")
def api_monolithe_import():
    # Clichés pleine résolution en base64 : un export dépasse vite les 50 Mo globaux.
    # Levée ici seulement, après le contrôle du rôle (Flask >= 3.1).
    request.max_content_length = 150 * 1024 * 1024
    f = request.files.get("fichier")
    if not f:
        return jsonify({"error": "Aucun fichier"}), 400
    try:
        d = json.load(f.stream)
    except (ValueError, UnicodeDecodeError):
        return jsonify({"error": f"{f.filename} : JSON illisible"}), 400
    if not isinstance(d, dict):
        d = {}
    module, interne = d.get("module"), str(d.get("dossier") or "").strip().upper()
    choix = (request.form.get("dossier") or "").strip().upper()
    dossier = choix or interne
    erreur = _verifier(module, dossier)
    if erreur:
        return jsonify({"error": f"{f.filename} : {erreur}"}), 400
    du_nom = dossier_du_nom(f.filename, module)
    if not choix and du_nom and du_nom != interne:
        return jsonify({"error": f"{f.filename} : le nom dit {du_nom}, le contenu dit {interne} "
                                 "— choisir le numéro"}), 409

    user = session.get("username", "")
    if dossier != interne:
        d["_dossier_export"] = interne
    d["dossier"] = dossier
    d["_submitted_by"] = user
    d["_submitted_at"] = datetime.now(timezone.utc).isoformat()
    d["_submitted_via"] = "monolithe"
    case_id, cree, n = importer(d, dossier, module, user)
    return jsonify({"status": "ok", "dossier": dossier, "module": module,
                    "base": "placenta" if module in PLACENTA else "foetus",
                    "case_id": case_id, "cree": cree, "cliches": n,
                    "recopie": module in RECOPIE or module in PLACENTA})
