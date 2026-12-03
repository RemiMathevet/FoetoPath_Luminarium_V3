# FoetoPath Luminarium V2

> Application de foetopathologie numerique : gestion de cas, biometrie,
> comptes rendus, viewer WSI et labellisation microscopique.

## Structure

| Repertoire | Role | Port | Stack |
|---|---|---|---|
| `Foeto/` | Hub admin (cas, CR, biometrie, PWA, auth) | 5004 | Flask, SQLite, Jinja2 |
| `Lumi/` | Viewer WSI + labellisation FOETO | 5080 | Flask, OpenSlide, OpenSeadragon |
| `Litanicus/` | Service de dictée (viewer, PWA, imports Monolithe) : Whisper puis Qwen3-Omni, file dans dictees.db ; son propre venv `.venv` | 5092 (127.0.0.1) | Flask, faster-whisper |
| `Voisins/` | Recherche par similarité d'image pour le viewer (bouton Voisins / touche S) : encodeurs ViT (TRNTR v1.0) + index de tuiles, orbite-max D4, un voisin par cas | 5091 (127.0.0.1) | Flask, torch (CPU) |

## Lancement

```bash
cd Foeto && python app.py --port 5004
cd Lumi && python app.py --port 5080 --root /media/SSDsamsung/slides
```

## Conventions

- Commit messages en francais
- Execution locale uniquement (P620)
- Venv partage : `~/Bureau/venv/`
