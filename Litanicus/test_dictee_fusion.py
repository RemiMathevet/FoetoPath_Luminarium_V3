"""Check minimal de la fusion des deux écoutes : python test_dictee_fusion.py"""
from app import _fusion_ecoutes as f

assert f("Cordon RAS.", "cordon RAS") == "Cordon RAS."                       # casse/ponctuation : accord
assert f("Cordon RAS.", None) == "Cordon RAS."                               # Voxtral absent : Whisper seul
assert f("On note un apaississement net", "On note un épaississement net") == \
    "On note un ⟨apaississement / épaississement⟩ net"
assert f("Villite discrète", "Villite") == "Villite ⟨discrète / ∅⟩"
assert f("Par en chyme, sans particularité", "Parenchyme en particulier") == \
    "⟨Par en chyme, sans particularité / Parenchyme en particulier⟩"      # « en » commun isolé : un seul bloc
print("ok")
