# Litanicus — service de dictée

Litanicus transcrit les dictées courtes d'un service d'anatomie pathologique : notes de lame, remarques de
macroscopie, champs de formulaire. Il tourne **sur un poste local**, sans cloud : le son et le texte ne
quittent jamais la machine.

Il ne fait que transcrire. Ce que devient le texte (note de lame, champ de macro, label) reste l'affaire
de l'application qui l'appelle. Un seul service sert toutes les sources de dictée, et un clip n'est jamais
transcrit deux fois.

## Dans la famille

Chaque brique s'installe seule ; on prend celle dont on a besoin.

| Besoin | Brique |
|---|---|
| Lire et annoter des lames | **Lumi** : le viewer seul |
| Gérer les cas : biométrie, comptes rendus, PWA, et le viewer | **Luminarium** : le hub Foeto avec Lumi |
| Saisir la macroscopie hors ligne sur un téléphone | **Monolithe** |
| Dicter | **Litanicus** |

Lumi et le hub savent appeler Litanicus. Le Monolithe enregistre le son hors ligne, et ses clips sont
transcrits à l'import. Litanicus marche aussi seul, derrière n'importe quelle application qui sait envoyer un
fichier audio en HTTP.

## Principe

```
clip audio ──► POST /clip ──► disque + dictees.db (file d'attente)
                                  │
                                  ├─► 1re écoute : Whisper large-v3-turbo (CPU, int8)
                                  │       texte disponible tout de suite pour l'appelant
                                  │
                                  └─► 2e écoute (facultative) : Qwen3-Omni
                                          accord      → texte tel quel
                                          divergence  → ⟨whisper / omni⟩
```

- **Les deux écoutes.** Whisper donne un texte en quelques secondes. Une seconde écoute par un modèle audio
  plus gros (Qwen3-Omni) repasse ensuite sur le même son. Là où les deux entendent la même chose, le texte
  reste tel quel. Là où elles divergent, le passage est gardé sous la forme `⟨version Whisper / version Omni⟩`
  (`∅` = rien entendu). **Aucune correction automatique :** c'est le pathologiste qui tranche, dans la note.
- **Sans seconde écoute.** Si le modèle n'est pas installé ou ne répond pas, le texte de Whisper sert seul.
- **La file vit dans la base.** Un clip déposé pendant un arrêt est repris au démarrage suivant.
- **Idempotent.** Un clip qui porte un `ext_id` déjà connu n'est pas retranscrit (import rejoué).

## Installation (Windows)

Pour Windows 10/11 64 bits, **rien à installer** : `Litanicus_Windows.zip` (release `windows-…` du dépôt
public) contient un Python portable, ses bibliothèques et le modèle Whisper.

1. Clic droit sur le ZIP → **Extraire tout…** → Extraire.
2. Double-clic sur **`Litanicus.bat`** : le service répond sur http://127.0.0.1:5092 au bout de quelques
   secondes. Fermer la fenêtre l'arrête.

Les clips et `dictees.db` vivent dans `donnees\`, à côté du lanceur. Aucun appel ne sort du poste : le modèle
est dans le ZIP. Le hub de Luminarium et le viewer Lumi du même PC le trouvent seuls (réglage `dictee_url`,
`http://127.0.0.1:5092` par défaut). Seule la 1re écoute (Whisper) est livrée ; la seconde reste possible
avec `OMNI_URL`, sur un poste qui la porte.

## Installation (Linux)

Litanicus a son propre environnement Python, à l'abri des mises à jour des autres applications :

```bash
cd Litanicus
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Au premier lancement, faster-whisper télécharge le modèle `large-v3-turbo` depuis Hugging Face (~1,6 Go,
une fois). Le calcul se fait sur le processeur (16 fils au plus), sans carte graphique.

## Lancement

```bash
.venv/bin/python app.py --port 5092
```

Le service écoute sur **127.0.0.1 seulement**. Il n'a pas d'authentification : ce sont le hub et le viewer
qui le relaient, avec leurs propres contrôles d'accès. **Ne jamais l'exposer directement sur le réseau.**

| Variable | Rôle | Défaut |
|---|---|---|
| `DICTEE_DB` | base SQLite des clips | `/media/SSDsamsung/db/dictees.db` |
| `DICTEE_DIR` | dossier des fichiers audio (un sous-dossier par `ref`) | `/media/SSDsamsung/db/dictees` |
| `OMNI_URL` | adresse de la seconde écoute (API compatible OpenAI) | `http://127.0.0.1:8083` |
| `DICTEE_VOCABULAIRE` | domaine cité dans la consigne de la seconde écoute (vide : aucun) | `pathologie placentaire` |
| `DICTEE_WHISPER` | modèle Whisper : nom Hugging Face ou dossier local | `large-v3-turbo` |
| `DICTEE_FILS` | fils de calcul de Whisper | nombre de cœurs, 16 au plus |
| `DICTEE_PORT` | port, si `--port` n'est pas donné | `5092` |

Exemple d'unité systemd (utilisateur) :

```ini
[Service]
WorkingDirectory=/chemin/vers/Litanicus
Environment=DICTEE_DB=/chemin/donnees/dictees.db DICTEE_DIR=/chemin/donnees/dictees
ExecStart=/chemin/vers/Litanicus/.venv/bin/python -u app.py --port 5092
Restart=on-failure
```

### Seconde écoute (facultative)

N'importe quel serveur qui expose `/v1/chat/completions` à la manière d'OpenAI et accepte un message
`input_audio` (WAV 16 kHz en base64). En pratique : `llama-server` (llama.cpp) avec Qwen3-Omni-30B-A3B en
GGUF et son projecteur audio. Il faut compter ~20 Go de mémoire, ce qui le réserve à un poste costaud.

Un tel serveur se met en veille quand il ne sert pas. Les appelants envoient `POST /reveil` à l'ouverture
d'une lame ou d'un formulaire, pour qu'il soit chargé avant la première dictée.

## API

`/clip` et `/clip/<id>` renvoient la ligne du clip en JSON (voir [Base](#base)), ou `{"error": …}`.

### `POST /clip` — déposer un clip

Formulaire multipart :

| Champ | | |
|---|---|---|
| `audio` | requis | le fichier (webm/opus, wav, mp3… : tout ce que lit FFmpeg) ; 20 Mo au plus |
| `source` | requis | `lumi`, `pwa` ou `monolithe` |
| `ref` | requis | lame ou n° de dossier (lettres, chiffres, `_ . -`, 80 caractères au plus) |
| `module`, `champ` | | où l'appelant rangera le texte |
| `ext_id` | | identifiant du clip chez l'appelant : un second dépôt du même `ext_id` renvoie le clip existant |
| `created_at` | | date de l'enregistrement, si elle diffère du dépôt |
| `attendre` | | `whisper` ou `fini` : répondre seulement quand l'étape est passée (90 s au plus) |

```bash
curl -s -F source=pwa -F ref=25P1234 -F module=macro -F champ=cordon \
     -F attendre=whisper -F audio=@clip.webm http://127.0.0.1:5092/clip
```

### `GET /clip/<id>` — relire un clip

Paramètres : `attendre=whisper|fini` et `delai` en secondes (90 par défaut, 900 au plus).

### `POST /reveil` — préparer la seconde écoute

Renvoie `{"reveil": true|false, "service": true}`, sans attendre la seconde écoute. Il y a au plus un réveil
toutes les 5 minutes. Un appelant qui n'obtient pas de réponse sait que Litanicus est absent.

## Base

Une table, `clips` :

| Colonne | |
|---|---|
| `source`, `ref`, `module`, `champ`, `ext_id` | ce que l'appelant a envoyé |
| `audio_path`, `created_at` | le son gardé sur disque |
| `texte_whisper` | 1re écoute |
| `texte_omni` | 2e écoute (`NULL` si elle n'a pas eu lieu) |
| `fusion` | texte final : Whisper, avec les divergences en `⟨whisper / omni⟩` |
| `etat` | `attente` → `omni` → `fini` (`erreur` si le son est illisible) |

## Brancher une application

- **Lumi (viewer).** Le réglage `dictee_url` pointe sur Litanicus. La touche V dicte une note de lame
  (`/api/slide/voice-note`), et la ligne est remplacée par la fusion quand la seconde écoute arrive
  (`/api/dictee`).
- **Hub Foeto (PWA).** Le réglage `dictee_url` est relayé par `/dictee/api/clip` et `/dictee/api/reveil`,
  avec l'authentification du hub. Un `textarea[data-dictee]` reçoit un bouton 🎙 (`static/dictee.js`). En
  salle, seul le texte Whisper est versé au champ, sans les `⟨⟩`.
- **Monolithe.** Le téléphone n'enregistre que le son. À l'import d'un export JSON, chaque clip part à
  Litanicus avec `ext_id` = l'identifiant du clip, et son texte est ajouté au champ.
- **Service absent.** Les boutons de dictée se cachent. Les clips d'un import Monolithe sont gardés, puis
  transcrits au retour du service : à l'import suivant, ou à la main avec `importer_jsons.py --dictees`.

## Données et sécurité

- Le son et les textes sont des données de patients : ils restent sur le poste. Une fois le modèle Whisper
  téléchargé, aucun appel ne sort de la machine. La seconde écoute doit elle aussi tourner en local.
- Le service n'écoute que sur 127.0.0.1 et n'a pas d'authentification : il doit rester derrière une
  application qui contrôle les accès.

## Limites connues

- La consigne envoyée à la seconde écoute cite un seul domaine pour tout le service (`DICTEE_VOCABULAIRE`,
  « pathologie placentaire » par défaut), pas un domaine par clip. Sur un clip presque vide, Omni peut
  renvoyer cette consigne au lieu d'une transcription. Le passage apparaît alors en `⟨…⟩` dans la note, à
  corriger à la main.
- Whisper tourne sans liste de vocabulaire : le jargon (« allanto-choriaux », « intervillite ») ressort
  parfois déformé, et c'est la seconde écoute qui le rattrape.
- Le départage automatique de certaines divergences par un modèle de langue appris sur les comptes rendus du
  service (`arbitrage_cr.py`) n'est pas publié : il s'appuie sur des comptes rendus réels. Sans lui, toutes
  les divergences restent à trancher.

## Tests

```bash
.venv/bin/python test_dictee_fusion.py    # fusion des deux écoutes, sans modèle ni réseau
```

## Fabriquer le ZIP Windows

```bash
./windows/release_windows.sh litanicus   # -> dist/Litanicus_Windows.zip, depuis le miroir public
```

Le ZIP réunit le code publié, un Python 3.12 portable avec les roues win_amd64 aux versions de
`requirements.txt` (faster-whisper, ctranslate2, PyAV avec son FFmpeg, onnxruntime, Flask), le modèle
`large-v3-turbo` pris dans le cache Hugging Face (`WHISPER_SRC`) et `Litanicus.bat`.

## Licence

Code : voir `LICENSE` à la racine du dépôt. Modèles : Whisper (OpenAI) et faster-whisper sous licence MIT ;
Qwen3-Omni sous Apache 2.0.
