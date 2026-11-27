"""FoetoPath — import en ligne de commande d'un dossier de JSON du Monolithe.

  python3 importer_jsons.py /chemin/jsons                  examen seul, rien n'est écrit
  python3 importer_jsons.py /chemin/jsons --appliquer      importe les lignes « importer »
     --numero "fichier.json=25P0001"                       tranche le numéro d'un fichier (répétable)
     --aussi "fichier.json"                                importe un fichier « choisir » tel quel (répétable)
     --sauf "fichier.json"                                 laisse un fichier de côté (répétable)

Même examen que la page /admin/monolithe (admin_monolithe_bp.examiner) : doublons du
lot, comparaison à la base, numéros douteux. Les fichiers importés, et les doublons
qu'un export plus récent remplace, passent dans <dossier>/importes/ ; le reste ne bouge pas.
"""

import argparse
import json
from pathlib import Path

import db
import persistent_config
import placenta_db as pdb
from admin_monolithe_bp import examiner, importer


def alleger(n):
    """Le JSON sans les clichés (les octets ne servent pas à comparer)."""
    if isinstance(n, dict):
        return {k: None if k == "data_base64" else alleger(v) for k, v in n.items()}
    return [alleger(x) for x in n] if isinstance(n, list) else n


def resume(d):
    if not d:
        return ""
    c = d["cliches"]
    return (f"{d['etat']} : {len(d['champs'])} champ(s), clichés +{len(c['ajoutes'])} "
            f"~{len(c['remplaces'])} -{len(c['retires'])}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dossier", type=Path, nargs="?")
    ap.add_argument("--appliquer", action="store_true")
    ap.add_argument("--numero", action="append", default=[], metavar="FICHIER=NUMERO")
    ap.add_argument("--aussi", action="append", default=[], metavar="FICHIER")
    ap.add_argument("--sauf", action="append", default=[], metavar="FICHIER")
    ap.add_argument("--user", default="import_cli")
    ap.add_argument("--dictees", action="store_true",
                    help="rattraper les dictées importées pendant une absence de Litanicus, sans rien importer")
    args = ap.parse_args()
    data_dir = persistent_config.get_db_directory()
    db.init_db(data_dir)
    pdb.init_db(data_dir)
    if args.dictees:
        from admin_monolithe_bp import rattraper_dictees
        print(f"{rattraper_dictees(args.user)} dictée(s) rattrapée(s).")
        return 0
    if not args.dossier:
        ap.error("dossier requis (ou --dictees)")
    choix = dict(x.rsplit("=", 1) for x in args.numero)

    chemins, lot = sorted(args.dossier.glob("*.json")), []
    inconnus = (set(choix) | set(args.aussi) | set(args.sauf)) - {p.name for p in chemins}
    if inconnus:
        ap.error(f"fichier(s) absent(s) : {', '.join(sorted(inconnus))}")
    for p in chemins:
        try:
            d = json.loads(p.read_text(encoding="utf-8-sig"))
        except ValueError:
            d = {}
        d = d if isinstance(d, dict) else {}
        lot.append({"nom": p.name, "dossier": d.get("dossier"), "module": d.get("module"),
                    "exported_at": d.get("exported_at"), "contenu": alleger(d), "choix": choix.get(p.name)})
    lignes = examiner(lot)
    for l in sorted(lignes, key=lambda l: (l["dossier"], l["module"] or "", l["exported_at"])):
        print(f"{l.get('conseil') or 'REFUS':9s} {l['nom']:44s} → {l['dossier']:12s} "
              f"{l.get('base_cible', ''):8s} {'' if l.get('cas_existant') else 'nouveau cas'}")
        for t in [l["erreur"], *l["alertes"], l.get("suivant") and f"remplacé par {l['suivant']}",
                  l.get("diff_lot") and f"vs {l['diff_lot']['avec']} — {resume(l['diff_lot'])}",
                  l.get("diff_base") and f"vs base ({l['deja_importe'][:10]}) — {resume(l['diff_base'])}"]:
            if t:
                print(f"            {t}")
        d = l.get("diff_base") if (l.get("diff_base") or {}).get("etat") not in (None, "identique") else l.get("diff_lot")
        for c in (d or {}).get("champs", [])[:15] if l.get("conseil") != "ignorer" else []:
            print(f"              {c['champ']} : {c['avant']!r} → {c['apres']!r}")

    if not args.appliquer:
        return
    ranges = args.dossier / "importes"
    ranges.mkdir(exist_ok=True)
    # Ordre d'export : le plus récent est écrit en dernier.
    for p, l in sorted(zip(chemins, lignes), key=lambda x: x[1]["exported_at"]):
        if l["erreur"] or p.name in args.sauf:
            continue
        if l["conseil"] == "importer" or p.name in args.aussi:
            d = json.loads(p.read_text(encoding="utf-8-sig"))
            if l["dossier"] != l["interne"]:
                d["_dossier_export"] = l["interne"]
            d.update(dossier=l["dossier"], _submitted_by=args.user, _submitted_via="monolithe_cli")
            case_id, cree, n = importer(d, l["dossier"], l["module"], args.user)
            print(f"  ✓ {p.name} → {l['dossier']} (cas {case_id}{', créé' if cree else ''}, {n} clichés)", flush=True)
        elif l["conseil"] != "ignorer":
            continue
        p.rename(ranges / p.name)


if __name__ == "__main__":
    main()
