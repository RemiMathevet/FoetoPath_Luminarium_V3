"""Conclusion viewer du CR placenta : une ligne par item, jamais épelée ; « Absence de » seulement après lecture."""
import placenta_cr_templates as pcr
from jinja2 import Environment


def test_conclusion_lignes_pas_lettres():
    vide = pcr.build_viewer_conclusion_items({"diagnoses_by_tissue": {}, "annotations_by_tissue": {}})
    assert list(vide) == []                                   # rien lu : pas d'« Absence de »
    lu = pcr.build_viewer_conclusion_items({"diagnoses_by_tissue": {"membranes": ["normales"]},
                                            "annotations_by_tissue": {}})
    assert lu[-1].startswith("Absence de : villite") and len(lu) == 1
    env = Environment()
    boucle = env.from_string("{% for d in c %}  - {{ d }}\n{% endfor %}").render(c=lu)
    assert boucle == "  - " + lu[-1] + "\n"                    # une ligne, pas une lettre par ligne
    assert env.from_string("{{ c }}").render(c=lu) == lu[-1]  # gabarit utilisateur : texte joint
