# FFE Tournament Tracker — Documentation

---

## 1. Structure des fichiers

```
Suivi partie/
│
├── app.py              ← Serveur web Flask (backend)
├── scraper.py          ← Récupération et parsing des pages FFE
│
└── templates/
    └── index.html      ← Interface utilisateur (frontend, tout-en-un)
```

---

## 2. `app.py` — Serveur Flask

**Rôle** : lance un serveur HTTP local sur le port 5000, expose deux routes.

| Route | Description |
|---|---|
| `GET /` | Sert `index.html` |
| `GET /api/tournament/<ref>` | Retourne les données JSON du tournoi |
| `GET /api/tournament/<ref>?refresh=1` | Force le re-scrape (vide le cache) |
| `GET /api/cache/clear` | Vide tout le cache |

**Cache** : dictionnaire Python `_cache = {}` en mémoire (avec verrou `threading.Lock`).
⚠️ Le cache est perdu à chaque redémarrage du serveur — c'est voulu.

**Pour modifier** : changer le port → ligne `app.run(host='0.0.0.0', port=5000)`.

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

### Pages FFE scrapées

| URL | Contenu |
|---|---|
| `FicheTournoi.aspx?Ref=N` | Info tournoi (nom, dates, adresse, cadence) |
| `Resultats.aspx?URL=...&Action=Ga` | Grille américaine (résultats par ronde) |
| `Resultats.aspx?URL=...&Action=Ls` | Liste des joueurs (avec clubs) |
| `Resultats.aspx?URL=...&Action=01..NN` | Appariements de chaque ronde (numéro d'échiquier) |

### Format des cellules de grille

```
+47N  →  victoire contre joueur rang 47, jouant Noir
-3B   →  défaite contre rang 3, jouant Blanc
=22N  →  nulle contre rang 22, jouant Noir
47N   →  partie en cours (pas de signe + - =)
      →  vide = ronde non jouée (upcoming)
```

### Détection du statut du tournoi

| Condition | Statut retourné |
|---|---|
| Pas de lien Resultats.aspx sur la page | `not_started` |
| Aucune ronde jouée | `not_started` |
| Au moins une partie `ongoing` | `ongoing` |
| La dernière ronde a des résultats, aucune `ongoing` | `finished` |
| Sinon | `ongoing` |

### Où trouver les clubs

Les clubs sont dans la page **Action=Ls** (liste joueurs), colonne index 7.
La correspondance `opponent_club` se fait par **nom normalisé** (`_norm()` = `.upper().strip()`),
car les noms dans la grille et dans la liste joueurs sont identiques.

---

## 4. `index.html` — Interface (SPA)

Fichier unique HTML/CSS/JS — pas de dépendance externe.

### Structure HTML

```
#app
 ├── .header          ← Saisie ref, nom tournoi, dates/adresse/cadence
 ├── #statusBanner    ← Bannière colorée (terminé / en cours / pas commencé)
 ├── .tabs            ← Onglets : Dashboard | Fiche joueur
 └── .content
      ├── #panel-dashboard
      │    └── .dashboard
      │         ├── .sidebar   ← Filtre rondes, liste joueurs, légende
      │         └── #mainView  ← Synthèse + Matrice des rondes
      └── #panel-fiche         ← Fiche détaillée d'un joueur
```

### Variables CSS importantes

```css
--bg, --surface, --surface2  ← couleurs de fond
--accent                     ← bleu principal
--win / --loss / --draw      ← couleurs résultats
--opp-dim                    ← teinte colonnes adversaire
```

### Fonctions JS importantes

| Fonction | Rôle |
|---|---|
| `loadTournament(refresh)` | Appel API, peuple l'interface |
| `buildDashboard()` | Construit sidebar + zone principale |
| `buildSummary()` | Tableau synthèse multi-joueurs |
| `buildMatrix()` | Tableau matrice rondes × joueurs |
| `matrixCell(rd, sc)` | HTML d'une cellule de matrice |
| `renderFiche()` | Fiche détaillée d'un joueur |
| `runningScores(rounds)` | Calcule le score cumulatif par ronde |
| `splitName(fullName)` | "DUPONT Jean" → {surname, firstname} |
| `parseRef(raw)` | Extrait le numéro depuis URL ou saisie brute |
| `showStatusBanner(status, ...)` | Affiche la bannière de statut |
| `filterPlayers(val)` | Filtre la liste joueurs sans perdre le focus |

### STATE global

```javascript
STATE = {
  data: null,             // données JSON du tournoi
  selectedPlayers: Set,   // nrs des joueurs sélectionnés
  focusRound: null,       // ronde filtrée (null = toutes)
  playerFilter: '',       // texte de recherche joueurs
}
```

---

## 5. Flux de données

```
Navigateur                Flask (app.py)              scraper.py            echecs.asso.fr
   │                           │                           │                      │
   │── GET /api/tournament/N ──►                           │                      │
   │                           │── scrape_tournament(N) ──►                      │
   │                           │                           │── HTTP GET × 4..12 ─►
   │                           │                           │◄── HTML pages ───────│
   │                           │◄── JSON data ─────────────│                      │
   │◄── JSON ──────────────────│                           │                      │
   │                           │                           │                      │
   │  (JS builds UI from JSON) │                           │                      │
```

---

## 6. Où modifier quoi

| Je veux... | Fichier | Endroit |
|---|---|---|
| Changer le port | `app.py` | dernière ligne |
| Ajouter un champ scraped | `scraper.py` | `_extract_tournament_meta` ou `parse_grid` |
| Changer la détection de statut | `scraper.py` | bloc `# Determine tournament status` |
| Modifier l'affichage d'une cellule matrice | `index.html` | `matrixCell()` |
| Modifier la fiche joueur | `index.html` | `renderFiche()` |
| Changer les couleurs | `index.html` | `:root { --... }` |
| Modifier la mise en page mobile | `index.html` | `@media (max-width: 767px)` |
| Ajouter une colonne à la fiche | `index.html` | `renderFiche()` (th + td) |
