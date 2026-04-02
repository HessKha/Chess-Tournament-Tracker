# FFE Tournament Tracker — Documentation Technique

> Version courante : **v2** (multi-tournois, auto-refresh, onglet Tournois)

---

## 1. Structure des fichiers

```
Suivi partie/
│
├── app.py              ← Serveur web Flask (backend)
├── scraper.py          ← Récupération et parsing des pages FFE
├── wsgi.py             ← Point d'entrée WSGI (PythonAnywhere / gunicorn)
├── requirements.txt    ← Dépendances Python (Flask, requests, bs4)
├── .gitignore
│
└── templates/
    └── index.html      ← Interface utilisateur (SPA — HTML/CSS/JS tout-en-un)
```

---

## 2. `app.py` — Serveur Flask

**Rôle** : lance un serveur HTTP local sur le port 5000, expose les routes API.

| Route | Description |
|---|---|
| `GET /` | Sert `index.html` via `render_template` |
| `GET /api/tournament/<ref>` | Retourne les données JSON du tournoi (depuis cache si disponible) |
| `GET /api/tournament/<ref>?refresh=1` | Force le re-scrape, écrase le cache |
| `GET /api/cache/clear` | Vide tout le cache en mémoire |

**Cache** : dictionnaire Python `_cache = {ref: data}` en mémoire, protégé par `threading.Lock`.
Le backend supporte nativement **plusieurs tournois** simultanés — chaque `ref` est une entrée indépendante.
⚠️ Le cache est perdu à chaque redémarrage du serveur.

**Pour modifier le port** → dernière ligne : `app.run(host='0.0.0.0', port=5000)`.

---

## 3. `scraper.py` — Parsing FFE

### Fonctions principales (dans l'ordre d'appel)

```
scrape_tournament(ref)
 ├── find_tournament_results_path(ref)      → (path, fiche_soup, has_results_link)
 ├── _extract_tournament_meta(fiche_soup)   → (name, {dates, address, cadence})
 ├── get_tournament_info(grid_soup, ref)    → {name, rounds, ref}
 ├── parse_players_list(soup)               → {nr: {nr, name, elo, club}}
 ├── parse_grid(soup, players)              → ({key: {nr, name, elo, pts, rounds}}, num_rounds)
 │    └── _parse_round_cell(text)           → {result, opponent_nr, color, raw}
 └── parse_round_pairings(soup)             → {(white_norm, black_norm): {board, ...}}
```

### Structure du JSON retourné par `scrape_tournament()`

```json
{
  "tournament": {
    "ref": "70439",
    "name": "Nom du tournoi",
    "rounds": 7,
    "status": "finished | ongoing | not_started",
    "dates": "01/03/2025 au 08/03/2025",
    "address": "Salle des fêtes, 06000 Nice",
    "cadence": "Rapide 15'+10\""
  },
  "players": {
    "5": {
      "nr": 5,
      "name": "DUPONT Jean",
      "elo": 1850,
      "pts": 4.5,
      "club": "Nice Échecs",
      "rounds": [
        {
          "round": 1, "result": "win",
          "opponent_nr": 12, "opponent_name": "MARTIN Paul",
          "opponent_elo": 1780, "opponent_club": "AS Monaco",
          "color": "Blanc", "board": 3, "raw": "+12N"
        }
      ]
    }
  },
  "num_rounds": 7
}
```

**Valeurs possibles de `result`** : `win`, `loss`, `draw`, `bye`, `ongoing`, `upcoming`, `unknown`
**Valeurs possibles de `color`** : `Blanc`, `Noir`, `null`

### Pages FFE scrapées

| URL | Contenu |
|---|---|
| `FicheTournoi.aspx?Ref=N` | Info tournoi (nom, dates, adresse, cadence) |
| `Resultats.aspx?URL=...&Action=Ga` | Grille américaine (résultats par ronde) |
| `Resultats.aspx?URL=...&Action=Ls` | Liste des joueurs (avec clubs) |
| `Resultats.aspx?URL=...&Action=01..NN` | Appariements de chaque ronde (échiquier) |

### Format des cellules de grille

```
+47N  →  victoire contre rang 47, jouait Noir
-3B   →  défaite contre rang 3, jouait Blanc
=22N  →  nulle contre rang 22, jouait Noir
47N   →  partie en cours (pas de signe)
      →  vide = ronde non jouée (upcoming)
```

### Détection du statut

| Condition | Statut |
|---|---|
| Pas de lien `Resultats.aspx` sur la page | `not_started` |
| Aucune ronde jouée | `not_started` |
| Au moins une partie `ongoing` | `ongoing` |
| Dernière ronde a des résultats, aucune `ongoing` | `finished` |
| Sinon | `ongoing` |

### Clubs adversaires

Issus de la page `Action=Ls`. Correspondance par **nom normalisé** (`_norm()` = `.upper().strip()`).

### Timeout réseau

`SESSION.get(url, timeout=20)` — si echecs.asso.fr est lent, le message
`"Read timed out"` s'affiche dans l'interface. Augmenter la valeur si nécessaire (ligne `get_page`).

---

## 4. `index.html` — Interface (SPA)

Fichier unique HTML/CSS/JS. Aucune dépendance externe (pas de CDN, pas de framework).

### Structure HTML

```
#app
 ├── .header
 │    ├── .ref-form        ← Saisie numéro/URL + bouton Ajouter
 │    ├── #tournamentList  ← Badges des tournois chargés (.t-badge)
 │    └── .refresh-ctrl    ← Sélecteur Manuel/Auto + bouton Rafraîchir
 │                           + #countdown (décompte) + #lastUpdate (heure MàJ)
 ├── .tabs                 ← Onglets : Dashboard | Fiche joueur | Tournois
 └── .content
      ├── #panel-dashboard
      │    └── .dashboard
      │         ├── .sidebar
      │         │    ├── #statusSection  ← Statuts de chaque tournoi
      │         │    ├── #roundPills     ← Filtre par ronde
      │         │    └── #playerListItems ← Liste joueurs (avec club + badge tournoi)
      │         └── #mainView           ← Synthèse + Matrice des rondes
      ├── #panel-fiche                  ← Fiche détaillée d'un joueur
      └── #panel-tournois               ← Infos pratiques par tournoi (.t-info-card)
```

### Variables CSS

```css
--bg, --surface, --surface2  ← arrière-plans
--accent / --accent-dim      ← bleu principal / foncé
--win / --loss / --draw      ← vert / rouge / orange
--ongoing                    ← bleu clair (en cours)
--opp-dim / --opp-border     ← teinte colonnes adversaire
```

### STATE global

```javascript
STATE = {
  tournaments: {},          // { ref: apiResponseData } — plusieurs tournois possibles
  selectedPlayers: Set,     // Set<"ref:nr"> — clé composite (ex: "70439:5")
  focusRound: null,         // ronde filtrée (null = toutes)
  playerFilter: '',         // texte de recherche (cherche sur nom + club + tournoi)
  autoRefresh: 0,           // intervalle auto-refresh en ms (0 = manuel)
  autoRefreshTimer: null,   // handle setInterval
  _countdownTarget: null,   // Date — prochain déclenchement auto
  _countdownTicker: null,   // handle setInterval du compteur UI
  _refreshing: false,       // verrou anti double-refresh
  _lastRefreshTime: null,   // Date — dernière mise à jour réussie
}
```

**Clé composite** : `"ref:nr"` (ex. `"70439:5"`) — identifie un joueur de manière unique même en multi-tournois.

### Fonctions JS — tableau complet

#### Gestion des tournois

| Fonction | Rôle |
|---|---|
| `addTournament(ref?)` | Parse l'input, appelle `_fetchTournament`. Si le tournoi est déjà chargé, le rafraîchit. |
| `_fetchTournament(ref, forceRefresh)` | Fetch `/api/tournament/ref`, stocke dans `STATE.tournaments[ref]`, rebuild toute l'UI |
| `removeTournament(ref)` | Supprime un tournoi, nettoie `selectedPlayers`, rebuild |
| `refreshAllTournaments()` | Re-fetch tous les tournois en parallèle (`Promise.all`), préserve la sélection |
| `parseRef(raw)` | Extrait le numéro depuis une URL FFE ou une saisie brute |

#### Auto-refresh

| Fonction | Rôle |
|---|---|
| `setAutoRefresh(ms)` | Configure le timer. Mode manuel (0) : affiche le bouton Rafraîchir. Mode auto (>0) : lance `setInterval`, cache le bouton, affiche le décompte |
| `_startCountdownTicker()` | Lance le ticker 1s qui met à jour `#countdown` |
| `_stopCountdownTicker()` | Arrête le ticker et vide `#countdown` |
| `_setLastRefresh()` | Enregistre l'heure et l'affiche dans `#lastUpdate` |

#### Construction de l'UI

| Fonction | Rôle |
|---|---|
| `renderTournamentBadges()` | Génère les `.t-badge` dans `#tournamentList` (avec point coloré + statut) |
| `buildDashboard()` | Reconstruit toute la sidebar + `#mainView` |
| `buildTournoisPanel()` | Génère les cartes d'info dans `#panel-tournois` |
| `updateStatusSection()` | Met à jour `#statusSection` dans la sidebar (statuts des tournois) |
| `updateRoundPills()` | Regenere les pills de ronde (union de tous les tournois) |
| `updatePlayerListItems()` | Regenere la liste joueurs (filtrée + avec club/badge tournoi) |
| `refreshMainView()` | Appelle `buildSummary()` + `buildMatrix()` et inject dans `#mainView` |
| `buildSummary()` | Tableau synthèse : Joueur, Elo, Club, Tournoi, Score, Dernière ronde, Ronde focus |
| `buildMatrix()` | Matrice rondes × joueurs, avec ligne-groupe par tournoi si multi |
| `_matrixRow(p, ref, N, focusR)` | Génère une `<tr>` pour un joueur dans la matrice |
| `matrixCell(rd, sc)` | HTML d'une cellule de matrice (résultat + adversaire + club + score) |
| `buildFicheSelector()` | Peuple le `<select>` de la fiche (valeur `"ref:nr"`) |
| `renderFiche()` | Fiche détaillée d'un joueur (parse `"ref:nr"` depuis le select) |
| `_resetUI()` | Réinitialise tout le DOM (appelé quand tous les tournois sont retirés) |

#### Helpers et interactions

| Fonction | Rôle |
|---|---|
| `_allPlayers()` | Retourne `[{ref, nr, player, tournamentName}]` — agrégat de tous les tournois |
| `_applyFilter(items)` | Filtre les joueurs selon `STATE.playerFilter` (cherche sur nom + club + tournoi simultanément) |
| `getSelectedPlayers()` | Retourne les joueurs sélectionnés triés par nom |
| `togglePlayer(key)` | Sélectionne/désélectionne un joueur (clé `"ref:nr"`) |
| `selectAll()` | Sélectionne tous les joueurs visibles (selon filtre actif) |
| `selectNone()` | Vide la sélection |
| `setFocusRound(r)` | Change la ronde focus |
| `filterPlayers(val)` | Met à jour `STATE.playerFilter` et rebuild la liste |
| `openFiche(ref, nr)` | Bascule sur l'onglet Fiche et affiche le joueur |
| `switchTab(name)` | Change l'onglet actif |
| `shortTournamentName(ref)` | Nom tronqué ≤30 chars pour badges et labels |
| `statusDotColor(status)` | Couleur CSS du point de statut |
| `runningScores(rounds)` | Calcule le score cumulatif par ronde → `[{before, after}]` |
| `opponentScoreBefore(name, round, ref)` | Score de l'adversaire avant une ronde donnée |
| `isTournamentComplete(player, ref)` | Vrai si toutes les rondes du tournoi sont jouées |
| `splitName(fullName)` | "DUPONT Jean" → `{surname, firstname}` |

---

## 5. Flux de données

```
Navigateur                  Flask (app.py)              scraper.py          echecs.asso.fr
   │                              │                          │                     │
   │── GET /api/tournament/N ────►│                          │                     │
   │                              │── scrape_tournament(N) ─►│                     │
   │                              │                          │── HTTP GET × 4..12 ►│
   │                              │                          │◄── HTML pages ───── │
   │                              │◄── JSON data ────────────│                     │
   │◄── JSON ─────────────────────│                          │                     │
   │                              │                          │                     │
   │  STATE.tournaments[N] = data │                          │                     │
   │  buildDashboard / Tournois / Fiche                       │                     │
```

**Multi-tournois** : plusieurs appels `GET /api/tournament/<ref>` indépendants. Le cache backend stocke chaque ref séparément. Le frontend agrège les joueurs de tous les tournois via `_allPlayers()`.

---

## 6. Où modifier quoi

| Je veux… | Fichier | Endroit |
|---|---|---|
| Changer le port | `app.py` | `app.run(port=...)` |
| Augmenter le timeout réseau | `scraper.py` | `SESSION.get(url, timeout=20)` |
| Ajouter un champ scraped (ex: arbitre) | `scraper.py` | `_extract_tournament_meta()` |
| Changer la détection de statut | `scraper.py` | bloc `# Determine tournament status` |
| Modifier une cellule de la matrice | `index.html` | `matrixCell()` |
| Modifier la fiche joueur | `index.html` | `renderFiche()` |
| Modifier les infos affichées dans l'onglet Tournois | `index.html` | `buildTournoisPanel()` |
| Changer les statuts affichés dans la sidebar | `index.html` | `updateStatusSection()` |
| Ajouter une colonne au tableau synthèse | `index.html` | `buildSummary()` (th + td) |
| Changer les couleurs | `index.html` | `:root { --... }` |
| Modifier la mise en page mobile | `index.html` | `@media (max-width: 767px)` |
| Déployer sur PythonAnywhere | `wsgi.py` | voir instructions en commentaire |

---

## 7. Déploiement

Voir `DEPLOIEMENT.md` pour les 4 options (exe local, Wi-Fi LAN, PythonAnywhere, ngrok).

**Clé pour PythonAnywhere** : le fichier `wsgi.py` expose `app` sous le nom `application`
et insère le répertoire du projet dans `sys.path` pour que `scraper.py` soit importable.
