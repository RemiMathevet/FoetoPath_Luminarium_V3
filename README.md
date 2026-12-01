# FoetoPath Luminarium

Application de fœtopathologie numérique pour l'examen post-mortem fœtal et
placentaire : gestion des dossiers, biométrie, comptes rendus, lecture de lames
virtuelles et labellisation microscopique.

**Ce logiciel n'est pas un dispositif médical.** Voir [`LICENSE`](LICENSE), § 7.

Ce README est le même dans les deux dépôts : **V2**, privé, qui fait référence,
et **V3**, miroir public généré depuis V2 (voir « Miroir public » plus bas).

## Architecture

```
Foeto/       Hub d'administration          Flask   port 5004
Lumi/        Viewer WSI + labellisation    Flask   port 5080  (127.0.0.1)
Litanicus/   Service de dictée             Flask   port 5092  (127.0.0.1)
```

Chaque brique s'installe seule ; on prend celle dont on a besoin.

| Besoin | Brique |
|---|---|
| Lire et annoter des lames | **Lumi** : le viewer seul ([`Lumi/README.md`](Lumi/README.md)) |
| Gérer les cas : biométrie, comptes rendus, PWA, et le viewer | **Luminarium** : le hub Foeto avec Lumi |
| Saisir la macroscopie hors ligne sur un téléphone | **Monolithe** (dépôt à part) |
| Dicter | **Litanicus** ([`Litanicus/README.md`](Litanicus/README.md)) |

**Foeto** gère les cas (fœtus, placenta, pédiatrique), les biométries
(Guihard-Costa, Maroun, Muller-Brochut), les comptes rendus (Jinja2 puis
reformulation LLM via Magos), l'authentification (Argon2id + TOTP), l'audit et
les PWA de saisie terrain.

**Lumi** sert les lames MRXS/NDPI via OpenSlide et OpenSeadragon, avec
labellisation par termes FOETO, annotations géométriques et cartographe spatial.

### Ni le viewer ni la dictée ne sont exposés

Lumi et Litanicus écoutent sur `127.0.0.1` et n'ont pas d'authentification
native. Tout accès externe passe par le hub : il proxifie le viewer sous
`/viewer/*` (`Foeto/viewer_proxy_bp.py`) et relaie la dictée des PWA
(`Foeto/dictee_bp.py`), derrière `@login_required`. C'est un choix délibéré :
l'auth vit en un seul endroit. Exposer l'un des deux directement (tunnel dédié,
conteneur, bind `0.0.0.0`) casse ce modèle et impose de lui ajouter une auth
d'abord.

Le hub consomme en retour les données du viewer (diagnostics, `organ_status`,
annotations) pour rédiger la microscopie des comptes rendus.

## Prérequis

- Python 3.11+
- OpenSlide : `sudo apt install openslide-tools`
- SQLite 3

## Installation

```bash
python -m venv venv
source venv/bin/activate
pip install -r Foeto/requirements.txt -r Lumi/requirements.txt
```

## Lancement

```bash
cd Foeto && python app.py --port 5004 --data-dir /chemin/vers/data
cd Lumi  && python app.py --port 5080 --root /chemin/vers/lames
cd Litanicus && .venv/bin/python app.py --port 5092   # facultatif, venv propre : voir son README
```

Sans Litanicus, le hub importe quand même les saisies : les clips de dictée
attendent son retour et sont transcrits à ce moment-là.

Au premier lancement, le hub crée les bases et demande la configuration du
compte administrateur.

## Politique de données

### Rien de nominatif dans ce dépôt

Aucune donnée patient, aucun numéro d'examen réel, aucune photo ne sont versionnés.
Le code et les données vivent dans des arborescences séparées : les bases et les
dossiers de cas sont sous `--data-dir` (ou le paramètre `db_directory`, réglable
dans l'interface), jamais sous le dépôt.

### Bases par domaine

Chaque domaine a sa base SQLite, sans jointure inter-base ; les liens se font en
Python.

| Base | Contenu |
|---|---|
| `foetopath.db` | dossiers fœtus, biométrie, CR |
| `placenta.db` | dossiers placenta, modules, photos |
| `pediatrique.db` | dossiers pédiatriques |
| `divers.db` | curetages et prélèvements hors fœtus entier |
| `lames.db` | lames, labellisation, annotations |
| `dictees.db` | clips de dictée et leur transcription (Litanicus) |
| `auth.db` | comptes, rôles, secrets TOTP |
| `audit.db` | journal d'accès et de modification |
| `syndromes_foetaux.db` | terminologie FOETO/HPO (référence, non nominative) |

Périmètre de chiffrement : toutes sauf la dernière. Elles portent des
identifiants (`cases.numero_dossier`, `nom_mere`, `prenom_foetus`,
`bam_identity.ipp`, `divers_cases.numero_dossier`, `lames.nom_lame`,
`clips.ref`, et le texte dicté lui-même) ou des secrets d'authentification.
`syndromes_foetaux.db` n'a aucune colonne identifiante et reste **en clair** :
c'est de la terminologie publique.

Les connexions passent par un gestionnaire commun (`Foeto/db_core.py`,
`Lumi/database.py`) : WAL activé, `foreign_keys=ON`. Les contraintes
référentielles sont déclarées en forme colonne (`REFERENCES … ON DELETE
CASCADE`). Seule la migration legacy (`Foeto/db.py:_migrate_legacy_safe`) coupe
les FK, sur une connexion dédiée.

### Chiffrement au repos — SQLCipher, facultatif

Les bases du périmètre ci-dessus peuvent être chiffrées en AES-256 avec
SQLCipher. L'option est **désactivée par défaut** : sans clé, l'application tourne
sur le `sqlite3` de Python, comme avant, et leur confidentialité repose
entièrement sur le poste (chiffrement du disque s'il y en a un, droits du système
de fichiers).

Pour l'activer, dans chaque environnement (hub, viewer, Litanicus) :

```bash
pip install sqlcipher3-binary
export FOETOPATH_DB_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
```

La clé est une clé brute de 256 bits (64 caractères hexadécimaux), pas une phrase
de passe : SQLCipher n'a pas à la dériver à chaque ouverture, et le viewer ouvre
beaucoup de connexions. Le hub, le viewer, les scripts d'ingestion et Litanicus
lisent la même variable ; une clé mal formée arrête le démarrage. Une base créée
avec la clé naît chiffrée. Une base existante se migre une fois, services
arrêtés :

```bash
cd Foeto && python -c "import db_core; db_core.chiffrer_copie('foetopath.db', 'foetopath.chiffree.db')"
```

puis on remplace l'original par la copie, pour chaque base du périmètre
(`lames.db` et `dictees.db` comprises). `syndromes_foetaux.db` reste en clair.

À savoir avant d'activer :

- **Clé perdue = bases perdues**, sauvegardes comprises. Elle se garde hors de la
  machine, jamais à côté des bases ni dans leurs sauvegardes.
- Le chiffrement protège les **fichiers** : disque volé, copie de sauvegarde
  égarée, base partie par erreur. Il ne protège pas d'un programme qui tourne sous
  le même compte que les services, puisque la clé est dans leur environnement.
- Les copies déjà faites en clair (`*.backup_*.db`, anciens snapshots) le restent :
  à purger ou à chiffrer avec les bases vives, sinon le chiffrement n'apporte rien.
- L'outil `sqlite3` en ligne de commande ne lit plus les bases. La copie à chaud
  passe par `sqlcipher3` (ou le binaire `sqlcipher`) avec la même clé.
- Dans le code, `sqlite3` s'importe depuis `db_core` (hub) ou `database`
  (viewer), jamais directement : avec la clé, `Row` et les exceptions viennent de
  `sqlcipher3` et ne sont pas celles de la stdlib.
- Les releases Windows ne l'activent pas : la clé serait sur le même PC que les
  bases.

### Sauvegarde

Les bases et les dossiers de cas partent chaque nuit vers trois cibles, en
snapshots datés : les photos sont dédupliquées par hardlink d'un snapshot à
l'autre, et les plus anciens sont purgés en FIFO au-delà d'un plafond de taille.
Rien n'est écrasé — une journée corrompue produit un snapshot de plus, elle ne
remplace pas les précédents.

La copie à chaud d'une base SQLite se fait par `VACUUM INTO` ou
`sqlite3 .backup`, jamais par `cp` sur une base en écriture.

Deux disques cibles vivent dans le même boîtier que la source : ils protègent
d'une panne disque, pas d'un sinistre du poste. Seule la cible hors-site compte
comme copie de secours, et c'est elle qui **tire** les données, avec un accès en
lecture seule : le poste n'a aucun droit d'écriture chez elle, donc un
rançongiciel qui le contrôle ne peut pas effacer cette copie.

Le script de sauvegarde refuse de tourner tant que le verrou du canari existe
(voir plus bas) : on ne réplique pas un poste peut-être chiffré.

### Canari anti-rançongiciel

`canary_sentinel.py` surveille en inotify des répertoires-appâts. Rien n'y est
jamais créé ni modifié légitimement, donc le moindre événement est une alarme sans
faux positif, et la réaction est immédiate plutôt que différée au prochain passage
d'un cron.

Les appâts se posent en trois couches, du plus tôt mordu au plus tard :

| Où | Pourquoi |
|---|---|
| `$HOME` | Un rançongiciel arrivé par le navigateur ou le mail commence là, pas sur les disques de données |
| Racine de chaque disque | Il est mordu avant que le parcours ne descende dans les gros arbres |
| Dans les arbres de cas et de lames | Dernier filet, si le parcours commence par le milieu |

Seuls les appâts posés dans les arbres de cas ont besoin d'un nom commençant par
un point : le scan placenta crée un dossier par sous-répertoire trouvé, et un appât
visible y fabriquerait un faux cas. Rien n'énumère les racines de disque ni `$HOME`,
les appâts y sont donc visibles — ce qui est préférable, un parcours qui saute les
noms cachés les voit quand même.

L'appât se met dans un répertoire à lui, jamais en fichier nu à la racine d'un
disque : la surveillance porte sur le répertoire contenant, et une racine de disque
sert de zone de dépôt. Le moindre `cp` y déclencherait une fausse alarme.

La surveillance porte sur le **répertoire**, pas seulement sur les fichiers-appâts :
un rançongiciel qui écrit à côté puis supprime l'original ne déclenche aucun
événement de modification, et la note de rançon déposée dans chaque répertoire
parcouru est une création. Les appâts portent un contenu plausible — un
répertoire vide peut être sauté.

Sur les arbres qu'aucune sauvegarde ne parcourt, `--watch-read` ajoute l'ouverture
et la lecture aux événements surveillés. Personne n'ouvre jamais un appât, donc
une lecture dénonce la reconnaissance **avant** le chiffrement. C'est le
déclenchement le plus précoce disponible, mais c'est le seul qui puisse avoir un
faux positif : la lecture, contrairement à l'écriture, a des auteurs légitimes.
D'où trois garde-fous, un par lecteur légitime identifié.

Le parcours d'un répertoire n'est pas un événement de lecture (`IN_ISDIR` est
ignoré), sans quoi le `du` de la purge nocturne déclencherait chaque nuit. Ce
filtre suffit à mettre `ls`, `tree`, `find` et `du` hors de cause : aucun n'ouvre
le contenu d'un fichier. Ensuite, `backup_snapshot.sh` exclut les appâts du rsync,
sans quoi la sauvegarde les lirait tous les soirs — ils n'ont rien à faire dans
un snapshot de toute façon, `--seed` les recrée.

Reste `grep -r`, la seule commande courante qui lise vraiment les fichiers, et qui
descend dans les répertoires cachés. Un `--exclude-dir` sur le nom d'appât, posé
en alias, ferme le cas — mais un alias ne vaut que pour les shells interactifs :
un script qui grep récursivement dans un arbre surveillé en lecture doit porter
l'exclusion lui-même. Ce n'est pas théorique : le premier déclenchement réel du
canari est venu d'un `grep -r` non borné, et la chaîne a joué de bout en bout.

Au déclenchement, dans l'ordre : pose du verrou, coupure de la sortie réseau,
arrêt des unités systemd, des tunnels, des serveurs, puis mail. Le verrou d'abord
parce qu'un redémarrage peut courir contre nous ; le réseau avant les serveurs
parce que c'est le chemin d'entrée.

**Couper la sortie, pas les processus.** Tuer les tunnels ne tient pas : ce sont
des unités `Restart=on-failure`, et pour systemd un `SIGKILL` est un échec — elles
reviennent en quelques secondes. La sentinelle pose donc une règle nftables dans
une table à elle, qui bloque le port de l'edge Cloudflare en TCP et en UDP. Elle
survit aux redémarrages d'unité et vaut pour tous les tunnels, y compris ceux
ajoutés après coup : aucun inventaire à tenir à jour. Les processus sont tués
ensuite, pour l'effet immédiat ; s'ils reviennent, ils ne joignent plus personne.

Ce n'est pas une précaution théorique : le hub n'est pas la seule porte. Une
douzaine de services distincts tournent sur le même compte et écrivent dans les
mêmes arborescences, et le hub — Argon2id + TOTP — est le mieux défendu du lot.
Le jour de l'incident on veut « plus rien ne sort », pas « ces deux-là s'arrêtent ».

**Le verrou est ce qui empêche la résurrection.** Tuer un processus ne suffit
pas : un `Restart=always` le ramène en cinq secondes. `Foeto/app.py` et
`Lumi/app.py` refusent donc de démarrer tant que le fichier verrou existe et
sortent en code 66, que le lancement vienne de systemd, de nohup, d'un cron ou
de la main. L'unité met ce code en `RestartPreventExitStatus` pour ne pas boucler.
Le verrou survit au redémarrage du poste et ne se lève qu'à la main.

**Et le réseau doit y survivre aussi.** Le verrou est un fichier, la table
nftables vit en mémoire : un redémarrage la balaie. Sans rien de plus, un reboot
rouvre la sortie alors que le canari est toujours déclenché — le pire état, celui
où l'on croit tout fermé. `--systemd` émet donc une seconde unité, `oneshot`, qui
repose la règle au démarrage sous `ConditionPathExists=<verrou>`. C'est ce qui
rend supportable que seuls le hub et le viewer portent le verrou en dur : les dix
autres services peuvent bien revenir au boot, ils ne sont joignables par personne.

```bash
./canary_sentinel.py --self-check                    # événement → verrou, de bout en bout
./canary_sentinel.py --seed --watch <dir_appat>      # poser les appâts
./canary_sentinel.py --systemd --watch <dir_appat> \
    --port 5004 --port 5080 --tunnels-all            # les deux unités à installer
```

Ce que le canari ne couvre pas : le poste garde les droits d'écriture sur ses
deux cibles locales, donc un rançongiciel peut y effacer les snapshots
directement. La copie hors-site, tirée en lecture seule, est hors de sa portée,
mais elle n'est pas surveillée : inotify est local, il faudrait une sentinelle
sur la machine distante.

#### Lever le verrou à la main

Rien ne se relance tout seul, et c'est voulu. La levée est une décision, pas une
manipulation — le verrou dit *quand* et *quoi*, à vous de dire *pourquoi*.

```bash
cat ~/.foetopath_canary_tripped        # horodatage et événement déclencheur
```

Avant de lever, établir ce qui a bougé depuis cet horodatage — la question n'est
pas « le canari a-t-il eu raison », c'est « qu'est-ce qui a touché ce
répertoire » :

```bash
find <arbre_surveillé> -newermt '2026-01-01 12:00' -type f | head -50
ls -l <répertoire_appât>/              # les appâts eux-mêmes ont-ils changé ?
```

Un déclenchement compris et bénin (une manipulation à soi, un outil d'indexation)
se lève ainsi :

```bash
sudo nft delete table inet canari                       # rouvrir la sortie réseau
rm ~/.foetopath_canary_tripped
./canary_sentinel.py --seed --watch <répertoire_appât>   # réarmer si les appâts ont bougé
```

Ne pas oublier la table `nft` : sans elle, les serveurs redémarrent et paraissent
sains, mais aucun tunnel ne monte. C'est l'état le plus pénible à diagnostiquer —
tout est vert en local, rien ne répond de l'extérieur. L'unité de coupure au
démarrage, elle, n'a rien à défaire : elle est conditionnée au verrou, et se tait
d'elle-même dès qu'il disparaît.

Puis **relancer la sentinelle avant les serveurs** — sinon on rouvre l'accès sans
surveillance, et c'est précisément la fenêtre qu'on cherchait à fermer.

Si le déclenchement n'est pas expliqué, le verrou reste posé : débrancher le
réseau, monter la dernière sauvegarde saine en lecture seule, et comparer avant
de restaurer quoi que ce soit.

### Miroir public

Le dépôt de référence, **V2**, est privé. Le miroir public, **V3**, est produit
depuis V2 par `publish_public.sh` (présent dans V2 seulement), qui n'exporte que
le hub, le viewer et le service Litanicus, exclut les scripts de recherche et
`Foeto/feedback`, et **refuse de publier** si un numéro d'examen réel apparaît
dans le périmètre. Ne jamais éditer V3 à la main : il est écrasé à chaque
publication, et une correction s'y fait dans V2 puis se republie.

## Tests

```bash
python -m pytest Foeto/tests -q
FOETOPATH_DB_KEY=$(python -c "print('ab' * 32)") python -m pytest Foeto/tests -q   # bases chiffrées
```

La suite passe dans les deux modes : avec la clé, chaque base de test est créée
chiffrée.

Couverts : schéma et migrations, auth et TOTP, permissions, rate limiter, audit,
dossiers placenta, templates de CR. Et les quatre coutures entre composants
(`Foeto/tests/test_integration.py`) : liaison dossier ↔ lame, génération du CR
microscopique, accès WSI par le proxy, soumission PWA.

Les numéros de dossier des fixtures sont inventés — ce répertoire part dans le
miroir public, où `publish_public.sh` refuse tout numéro réel.

## Chantiers en cours

- **Scripts de recherche** (dépôt privé seulement) — ils ouvrent encore les bases
  avec le `sqlite3` de la stdlib : à migrer avant d'activer la clé sur une
  installation qui s'en sert.

Fait : canari anti-rançongiciel en production (appâts posés, unité systemd
active, déjà déclenché une fois en conditions réelles) ; copie hors-site tirée
en lecture seule ; chiffrement SQLCipher disponible en option ; release Windows de
Litanicus (`Litanicus_Windows.zip`, à côté de ceux de Lumi et de Luminarium).

## Licence

Licence de recherche, usage non commercial, avec clause de non-dispositif
médical (règlement UE 2017/745). Voir [`LICENSE`](LICENSE).
