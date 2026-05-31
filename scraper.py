"""
FFE Tournament Scraper
Parses echecs.asso.fr tournament pages to extract round-by-round player data.

HTML class conventions on FFE pages:
  papi_titre      — title row
  papi_small_t    — header row for grid (Action=Ga)
  papi_small_f/c  — data rows for grid
  papi_liste_t    — header row for player list / pairings
  papi_liste_f/c  — data rows for player list / pairings
"""
import re
import unicodedata
import requests
from bs4 import BeautifulSoup, NavigableString

BASE_URL = "https://echecs.asso.fr"
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'fr-FR,fr;q=0.9,en;q=0.8',
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


def get_page(url):
    r = SESSION.get(url, timeout=20)
    r.raise_for_status()
    return BeautifulSoup(r.content, 'html.parser')


# ---------------------------------------------------------------------------
# Tournament discovery
# ---------------------------------------------------------------------------

def find_tournament_results_path(ref):
    """
    Fetch FicheTournoi.aspx and extract the URL= path used in Resultats.aspx links.
    Returns (path, fiche_soup, has_results_link).
    has_results_link is True when an explicit Resultats.aspx link was found on the page,
    False when falling back to the default path (typically a not-yet-started tournament).
    """
    soup = get_page(f"{BASE_URL}/FicheTournoi.aspx?Ref={ref}")
    for a in soup.find_all('a', href=True):
        href = a['href']
        if 'Resultats.aspx' in href:
            m = re.search(r'[Uu][Rr][Ll]=([^&]+)', href)
            if m:
                return m.group(1), soup, True
    return f"Tournois/Id/{ref}/{ref}", soup, False


def _extract_tournament_meta(fiche_soup, ref):
    """
    Extract tournament name, dates, address and cadence from the FicheTournoi page.
    Returns (name: str, meta: dict) where meta has keys: dates, address, cadence.
    """
    name = f'Tournoi {ref}'
    meta = {'dates': '', 'address': '', 'cadence': ''}

    # ── Name: <h1> then <title> ──
    h1 = fiche_soup.find('h1')
    if h1:
        t = h1.get_text(' ', strip=True)
        if t:
            name = t
    if name == f'Tournoi {ref}':
        title_tag = fiche_soup.find('title')
        if title_tag:
            t = title_tag.get_text(strip=True)
            for sep in [' - Fédération', ' - FFE', ' | ', ' – ']:
                if sep in t:
                    t = t[:t.index(sep)].strip()
            if t:
                name = t

    # ── Extract labelled fields: Dates, Adresse, Cadence ──
    TARGET_LABELS = {
        'dates':   re.compile(r'^dates?$',    re.I),
        'address': re.compile(r'^adresse$',   re.I),
        'cadence': re.compile(r'^cadence$',   re.I),
    }

    def _cell_value(label_cell):
        """Return the text of the value cell adjacent to a label cell."""
        nxt = label_cell.find_next_sibling('td')
        if nxt:
            return nxt.get_text(' ', strip=True)
        row = label_cell.parent
        if row:
            cells = row.find_all('td')
            try:
                idx = cells.index(label_cell)
                if idx + 1 < len(cells):
                    return cells[idx + 1].get_text(' ', strip=True)
            except ValueError:
                pass
        return ''

    for cell in fiche_soup.find_all(['td', 'th']):
        label = cell.get_text(strip=True).rstrip(':').strip()
        for key, pattern in TARGET_LABELS.items():
            if not meta[key] and pattern.match(label):
                meta[key] = _cell_value(cell)

    return name, meta


def get_tournament_info(grid_soup, ref):
    """Extract tournament name and round count from the grid page's title row."""
    info = {'ref': str(ref), 'name': f'Tournoi {ref}', 'rounds': 0}
    titre = grid_soup.find('tr', class_='papi_titre')
    if titre:
        txt = titre.get_text(strip=True)
        # e.g. "U10 Championnat de LigueGrille américaine après la ronde 9"
        # Split on "Grille" or "Liste" etc. to get just the tournament name
        m = re.split(r'(?:Grille|Liste|Classement)', txt)
        if m:
            info['name'] = m[0].strip()
        # Extract round count
        rm = re.search(r'ronde\s+(\d+)', txt, re.IGNORECASE)
        if rm:
            info['rounds'] = int(rm.group(1))
    return info


# ---------------------------------------------------------------------------
# Standings / classement  (Action=Cl)
# Detects column positions from the header row; the key column is "Pl" (rank).
# ---------------------------------------------------------------------------

def parse_classement(soup):
    """
    Parse the standings page (Action=Cl).
    Returns {name_norm: {'rank': int, 'cat': str, 'club': str}}.
    'rank' is the official Pl value — tiebreaks already resolved by FFE.
    """
    standings = {}
    header = soup.find('tr', class_='papi_liste_t')
    if not header:
        return standings

    h_cells = header.find_all('td', recursive=False)
    h_texts = [_ascii(c.get_text(strip=True)) for c in h_cells]

    def _col(*kws):
        for kw in kws:
            for i, t in enumerate(h_texts):
                if t == kw or t.startswith(kw):
                    return i
        return None

    pl_col   = _col('pl')
    nom_col  = _col('nom')
    cat_col  = _col('cat')
    club_col = _col('club')

    # Abort if we cannot identify the two mandatory columns
    if pl_col is None or nom_col is None:
        return standings

    for cls in ('papi_liste_f', 'papi_liste_c'):
        for row in soup.find_all('tr', class_=cls):
            cells = row.find_all('td', recursive=False)
            n = len(cells)
            if pl_col >= n or nom_col >= n:
                continue
            pl_txt = cells[pl_col].get_text(strip=True)
            if not pl_txt.isdigit():
                continue
            rank = int(pl_txt)
            # Name may be wrapped in a papi_joueur_box > b
            nom_cell = cells[nom_col]
            box = nom_cell.find('div', class_='papi_joueur_box')
            if box:
                b = box.find('b')
                name = b.get_text(strip=True) if b else nom_cell.get_text(strip=True)
            else:
                name = nom_cell.get_text(strip=True)
            if not name:
                continue
            cat  = cells[cat_col].get_text(strip=True)  if cat_col  is not None and cat_col  < n else ''
            club = cells[club_col].get_text(strip=True) if club_col is not None and club_col < n else ''
            standings[_norm(name)] = {'rank': rank, 'cat': cat, 'club': club}

    return standings


# ---------------------------------------------------------------------------
# Players list  (Action=Ls)
# Columns: Nr(0), sex(1), Nom(2), Elo(3), Cat(4), Fede(5), Ligue(6), Club(7)
# ---------------------------------------------------------------------------

def parse_players_list(soup):
    """Returns {nr (int): {nr, name, elo, elo_raw, club}}."""
    players = {}
    header = soup.find('tr', class_='papi_liste_t')
    if not header:
        return players

    for cls in ('papi_liste_f', 'papi_liste_c'):
        for row in soup.find_all('tr', class_=cls):
            cells = row.find_all('td', recursive=False)
            if len(cells) < 3:
                continue
            nr_text = cells[0].get_text(strip=True)
            if not nr_text.isdigit():
                continue
            nr = int(nr_text)
            name = cells[2].get_text(strip=True)
            elo_raw = cells[3].get_text(strip=True) if len(cells) > 3 else ''
            elo = _parse_int(elo_raw)
            club = cells[7].get_text(strip=True) if len(cells) > 7 else ''
            cat  = cells[4].get_text(strip=True) if len(cells) > 4 else ''
            players[nr] = {'nr': nr, 'name': name, 'elo': elo, 'elo_raw': elo_raw, 'club': club, 'cat': cat}

    return players


# ---------------------------------------------------------------------------
# Grid / crosstable  (Action=Ga)
# Columns (direct TDs): Pl(0), sex(1), Nom(2), Elo(3), Cat(4), Fede(5),
#                        Ligue(6), R1(7)..RN(6+N), Pts(7+N), Tr(8+N), Bu(9+N), Perf(10+N)
# ---------------------------------------------------------------------------

def parse_grid(soup, players):
    """
    Parse the crosstable page.
    Returns ({player_key: {nr, name, elo, pts, rounds: [...]}}, num_rounds).

    IMPORTANT: Opponent numbers in round cells (e.g. +47N) refer to the **grid rank**
    (the Pl column), NOT the player-list number. We resolve them via a two-pass approach:
      Pass 1 — build rank_to_info: {grid_rank: {name, elo}}
      Pass 2 — parse each player's row and immediately resolve opponent names/elos.

    Row structure: only rows with exactly N_COLS direct <td> children are player rows.
    The Nom cell (index 2) contains a <div class="papi_joueur_box"><b>Name</b>...</div>.
    Sub-rows (opponent detail rows) have fewer direct cells and are skipped.
    """
    grid = {}

    header = soup.find('tr', class_='papi_small_t')
    if not header:
        return grid, 0

    h_cells = header.find_all('td', recursive=False)
    n_cols  = len(h_cells)
    h_texts = [c.get_text(strip=True) for c in h_cells]

    # Find round columns: header texts like 'R 1', 'R 2', ...
    round_cols = []   # list of (col_index, round_number)
    for i, h in enumerate(h_texts):
        m = re.match(r'R\s*(\d+)$', h)
        if m:
            round_cols.append((i, int(m.group(1))))

    if not round_cols:
        return grid, 0

    num_rounds = max(r for _, r in round_cols)

    # Find Pts column (first 'Pts' after last round column)
    last_round_col = round_cols[-1][0]
    pts_idx = None
    for i in range(last_round_col + 1, len(h_texts)):
        if h_texts[i] == 'Pts':
            pts_idx = i
            break

    def _player_rows():
        for cls in ('papi_small_f', 'papi_small_c'):
            for row in soup.find_all('tr', class_=cls):
                cells = row.find_all('td', recursive=False)
                if len(cells) != n_cols:
                    continue
                rank_txt = cells[0].get_text(strip=True)
                if not rank_txt.isdigit():
                    continue
                box   = cells[2].find('div', class_='papi_joueur_box')
                b_tag = box.find('b') if box else None
                name  = b_tag.get_text(strip=True) if b_tag else ''
                if name:
                    yield int(rank_txt), cells, name

    # Pass 1 — build grid rank → {name, elo}
    rank_to_info = {}
    for rank, cells, name in _player_rows():
        elo = _parse_int(cells[3].get_text(strip=True))
        rank_to_info[rank] = {'name': name, 'elo': elo}

    # Pass 2 — parse full player data
    # Use _norm() (strips accents + uppercase + collapses spaces) for stable matching
    name_to_nr = {_norm(v['name']): k for k, v in players.items()}

    for rank, cells, name in _player_rows():
        nr = _lookup_player_nr(name, name_to_nr)
        key = nr if nr is not None else f'rank_{rank}'

        elo = _parse_int(cells[3].get_text(strip=True))
        pts_raw = cells[pts_idx].get_text(strip=True) if pts_idx and pts_idx < len(cells) else ''
        pts = _parse_score(pts_raw)

        rounds = []
        for col_idx, round_num in round_cols:
            cell_text = cells[col_idx].get_text(strip=True).replace('\xa0', '').strip()
            parsed = _parse_round_cell(cell_text)
            parsed['round'] = round_num

            # Resolve opponent using grid rank
            opp_rank = parsed.get('opponent_nr')
            if opp_rank and opp_rank in rank_to_info:
                parsed['opponent_name'] = rank_to_info[opp_rank]['name']
                parsed['opponent_elo']  = rank_to_info[opp_rank]['elo']
            else:
                parsed['opponent_name'] = f'#{opp_rank}' if opp_rank else ''
                parsed['opponent_elo']  = 0

            rounds.append(parsed)

        grid[key] = {'nr': nr, 'name': name, 'elo': elo, 'pts': pts, 'rounds': rounds, 'rank': rank}

    return grid, num_rounds


def _parse_round_cell(text):
    """
    Parse one round cell from the grid (after stripping \xa0).
    Format: +47N  =91B  -1B  9N (ongoing)  '' (upcoming)
    B = Blanc (White), N = Noir (Black)
    + = win, - = loss, = = draw
    """
    text = text.strip()
    if not text:
        return {'result': 'upcoming', 'opponent_nr': None, 'color': None, 'raw': ''}

    up = text.upper()
    # Exempt / bye / forfeit
    if any(k in up for k in ('EXE', 'BYE', 'FRF', 'FOR', 'ABY', 'ABN')):
        sym = text[0] if text and text[0] in '+-=' else '+'
        return {
            'result': {'+': 'win', '-': 'loss', '=': 'draw'}.get(sym, 'bye'),
            'opponent_nr': None, 'color': None, 'raw': text, 'note': 'exempt'
        }

    # Standard result: +47N  -3B  =22N
    m = re.match(r'^([+\-=])(\d+)([BNbn])$', text)
    if m:
        sym, opp_nr, color_ch = m.group(1), int(m.group(2)), m.group(3).upper()
        return {
            'result': {'+': 'win', '-': 'loss', '=': 'draw'}[sym],
            'opponent_nr': opp_nr,
            'color': {'B': 'Blanc', 'N': 'Noir'}[color_ch],
            'raw': text
        }

    # Ongoing (paired but result not entered yet): 47N  3B
    m2 = re.match(r'^(\d+)([BNbn])$', text)
    if m2:
        opp_nr, color_ch = int(m2.group(1)), m2.group(2).upper()
        return {
            'result': 'ongoing',
            'opponent_nr': opp_nr,
            'color': {'B': 'Blanc', 'N': 'Noir'}[color_ch],
            'raw': text
        }

    return {'result': 'unknown', 'opponent_nr': None, 'color': None, 'raw': text}


# ---------------------------------------------------------------------------
# Round pairings  (Action=01 .. Action=NN)
# Columns: Ech(0), Pts(1), Blancs(2), Elo(3), Res(4), Noirs(5), Elo(6), Pts(7)
# ---------------------------------------------------------------------------

def parse_round_pairings(soup):
    """
    Parse one round's pairings page.
    Returns {(white_name_norm, black_name_norm): {board, result_raw, white_elo, black_elo}}.

    Column positions are detected from the header row to handle FFE page variants:
      Standard  : Ech(0), Pts(1), Blancs(2), Elo(3), Res(4), Noirs(5), Elo(6), Pts(7)
      Compact   : Ech(0), Blancs(1), Elo(2), Res(3), Noirs(4), Elo(5)
    """
    pairings = {}
    header = soup.find('tr', class_='papi_liste_t')
    if not header:
        return pairings

    # Detect column indices from header labels.
    # Use accent-stripped lowercase to handle "Résultat", "Éch", etc.
    h_cells = header.find_all('td', recursive=False)
    h_texts = [_ascii(c.get_text(strip=True)) for c in h_cells]

    def _find(keywords):
        for kw in keywords:
            for i, t in enumerate(h_texts):
                if kw in t:
                    return i
        return None

    white_col = _find(['blanc'])
    black_col = _find(['noir'])
    elo_cols  = [i for i, t in enumerate(h_texts) if 'elo' in t]
    white_elo_col = elo_cols[0] if len(elo_cols) > 0 else None
    black_elo_col = elo_cols[1] if len(elo_cols) > 1 else None
    res_col   = _find(['res'])

    # Fallback to fixed positions if header detection fails
    if white_col is None or black_col is None:
        white_col, white_elo_col, res_col, black_col, black_elo_col = 2, 3, 4, 5, 6
    else:
        # If elo columns were not found via header label, assume they immediately
        # follow the player-name columns (true for all known FFE page layouts).
        if white_elo_col is None:
            white_elo_col = white_col + 1
        if black_elo_col is None:
            black_elo_col = black_col + 1

    for cls in ('papi_liste_f', 'papi_liste_c'):
        for row in soup.find_all('tr', class_=cls):
            cells = row.find_all('td', recursive=False)
            n = len(cells)
            if n < 4:
                continue
            board_txt = cells[0].get_text(strip=True)
            if not board_txt.isdigit():
                continue
            board = int(board_txt)
            white = cells[white_col].get_text(strip=True) if white_col < n else ''
            black = cells[black_col].get_text(strip=True) if black_col < n else ''
            if not white or not black:
                continue
            white_elo = _parse_int(cells[white_elo_col].get_text(strip=True)) if white_elo_col and white_elo_col < n else 0
            black_elo = _parse_int(cells[black_elo_col].get_text(strip=True)) if black_elo_col and black_elo_col < n else 0
            result    = cells[res_col].get_text(strip=True) if res_col and res_col < n else ''

            key = (_norm(white), _norm(black))
            pairings[key] = {
                'board': board, 'result_raw': result,
                'white': white, 'black': black,
                'white_elo': white_elo, 'black_elo': black_elo,
            }

    return pairings


# ---------------------------------------------------------------------------
# Helpers — result parsing from pairings page
# ---------------------------------------------------------------------------

def _result_from_pairing(result_raw, is_white):
    """
    Determine a player's game result from the pairings-page result string.

    FFE / Papi formats observed:
        "1 - 0"   white wins         "0 - 1"   black wins
        "½ - ½"   draw               "X - X"   draw (Papi's half-point notation)
        "1 - F"   white wins (forf.) "F - 1"   black wins (forfeit)
        ""  / "*"  not yet played / ongoing

    is_white : True if this player had the white pieces.
    Returns  : 'win' | 'loss' | 'draw' | 'ongoing'
    """
    raw = str(result_raw).strip().replace('\xa0', '').replace(' ', '')
    if not raw or raw in ('', '*', '*-*', '-', '–'):
        return 'ongoing'      # paired but result not yet entered → in progress

    # Normalise separators and half-point symbols.
    # "X" is Papi software's notation for ½ (draw); replace before regex.
    raw = (raw.replace('–', '-')
              .replace('½', '.5')
              .replace(',', '.')
              .replace('X', '0.5')
              .replace('x', '0.5'))

    m = re.match(r'^([0-9.]+|F)[-]([0-9.]+|F)$', raw, re.IGNORECASE)
    if not m:
        return 'ongoing'

    w_str, b_str = m.group(1).upper(), m.group(2).upper()
    w_val = 0.0 if w_str == 'F' else _parse_score(w_str)
    b_val = 0.0 if b_str == 'F' else _parse_score(b_str)

    my_val  = w_val if is_white else b_val
    opp_val = b_val if is_white else w_val

    if my_val > opp_val:
        return 'win'
    if my_val < opp_val:
        return 'loss'
    if my_val == opp_val == 0.5:
        return 'draw'
    return 'ongoing'          # e.g. 0-0 or 1-1 (unusual; treat as in progress)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def scrape_tournament(ref):
    """
    Scrape a full tournament and return structured JSON-ready data.
    """
    path, _fiche_soup, has_results_link = find_tournament_results_path(ref)

    # Extract name + meta (dates, address, cadence) from the fiche page
    fiche_name, fiche_meta = _extract_tournament_meta(_fiche_soup, ref)

    # Tournament not yet started: no results link exists on the FFE page.
    # Still try to load the player list (pre-registration is often published).
    if not has_results_link:
        pre_players = {}
        try:
            pre_players = parse_players_list(
                get_page(f"{BASE_URL}/Resultats.aspx?URL={path}&Action=Ls")
            )
        except Exception:
            pass
        return {
            'tournament': {
                'ref': str(ref), 'name': fiche_name, 'rounds': 0,
                'status': 'not_started', **fiche_meta,
            },
            'players': {
                str(p['nr']): {
                    'nr': p['nr'], 'name': p['name'], 'elo': p['elo'],
                    'pts': 0, 'club': p.get('club', ''),
                    'cat': p.get('cat', ''), 'rank': None, 'rounds': [],
                }
                for p in pre_players.values()
            },
            'num_rounds': 0,
        }

    base = f"{BASE_URL}/Resultats.aspx?URL={path}"

    # Grid first (also used for tournament name)
    grid_soup = get_page(f"{base}&Action=Ga")
    info = get_tournament_info(grid_soup, ref)
    info['results_url'] = base + '&Action=Ga'  # Action=Ga required — bare URL crashes FFE server

    # Players list
    players = parse_players_list(get_page(f"{base}&Action=Ls"))

    # Grid data
    grid, num_rounds = parse_grid(grid_soup, players)

    # Reconcile: use the higher of (grid column headers) and (grid title round#).
    # The title ("après la ronde 2") is authoritative when the grid lags behind.
    num_rounds = max(num_rounds, info.get('rounds', 0))
    info['rounds'] = num_rounds

    # Round pairings — always fetch at least round 1 to detect pre-game pairings.
    rounds_to_fetch = max(num_rounds, 1)
    round_pairings = {}
    for rnd in range(1, rounds_to_fetch + 1):
        try:
            rp = parse_round_pairings(get_page(f"{base}&Action={rnd:02d}"))
            round_pairings[rnd] = rp
        except Exception:
            round_pairings[rnd] = {}

    # Probe additional rounds beyond what the grid / title reported.
    # The grid may lag: new pairings can be published before any result appears.
    # We probe one round ahead as long as we keep finding non-empty pairing pages.
    probe = rounds_to_fetch + 1
    consecutive_empty = 0
    while consecutive_empty < 2:          # allow one empty before stopping
        try:
            rp = parse_round_pairings(get_page(f"{base}&Action={probe:02d}"))
            if rp:
                round_pairings[probe] = rp
                probe += 1
                consecutive_empty = 0
            else:
                consecutive_empty += 1
                probe += 1
        except Exception:
            break

    # Reconcile num_rounds with non-empty pairing pages found
    paired = [k for k, v in round_pairings.items() if v]
    if paired:
        top = max(paired)
        if top > num_rounds:
            num_rounds = top
            info['rounds'] = top

    # If the grid is empty but the player list is populated, build skeleton entries
    # from Action=Ls — the authoritative source for player names.
    if not grid and players:
        for nr, pl in players.items():
            grid[nr] = {
                'nr': nr, 'name': pl['name'],
                'elo': pl.get('elo', 0), 'pts': 0, 'rank': None,
                'club': pl.get('club', ''), 'cat': pl.get('cat', ''),
                'rounds': [],
            }
    else:
        # Merge players from the player list that are absent from the grid.
        # This covers players who withdrew mid-tournament: they appear in Action=Ls
        # (the official registrant list) but have no row in the crosstable (Action=Ga).
        present_nrs = {pdata['nr'] for pdata in grid.values() if pdata.get('nr') is not None}
        for nr, pl in players.items():
            if nr not in present_nrs:
                grid[nr] = {
                    'nr': nr, 'name': pl['name'],
                    'elo': pl.get('elo', 0), 'pts': 0, 'rank': None,
                    'club': pl.get('club', ''), 'cat': pl.get('cat', ''),
                    'rounds': [],
                }

    # Ensure every player has a round entry for each known round.
    # This covers both skeleton players (all rounds missing) and grid players
    # where a new round has been paired but not yet reflected in the crosstable.
    for pdata in grid.values():
        existing = {rd['round'] for rd in pdata['rounds']}
        for rnd_num in range(1, num_rounds + 1):
            if rnd_num not in existing:
                pdata['rounds'].append({
                    'round': rnd_num, 'result': 'upcoming',
                    'opponent_nr': None, 'opponent_name': '',
                    'opponent_elo': 0, 'color': None,
                    'board': None, 'raw': '',
                })

    # Add board numbers via pairings cross-reference (opponent names already resolved)
    for pdata in grid.values():
        pname_norm = _norm(pdata['name'])
        for rd in pdata['rounds']:
            color    = rd.get('color')
            rnd      = rd['round']
            rd['board'] = None
            pairings = round_pairings.get(rnd, {})
            opp_norm = _norm(rd.get('opponent_name', ''))

            if color == 'Blanc':
                p = pairings.get((pname_norm, opp_norm)) or _fuzzy_pairing(pairings, pname_norm, opp_norm, True)
            elif color == 'Noir':
                p = pairings.get((opp_norm, pname_norm)) or _fuzzy_pairing(pairings, pname_norm, opp_norm, False)
            else:
                p = None

            if p:
                rd['board'] = p['board']
                if not rd.get('opponent_elo'):
                    rd['opponent_elo'] = p['black_elo'] if color == 'Blanc' else p['white_elo']

    # Backfill / update rounds from pairings page.
    # Covers two cases:
    #   1. 'upcoming' cells: grid doesn't have this round yet, pairings already published.
    #   2. 'ongoing' cells: grid shows the round as in-progress, but the pairings page
    #      may already have the final result (grid lags after last result is entered).
    for pdata in grid.values():
        pname_norm = _norm(pdata['name'])
        for rd in pdata['rounds']:
            # Skip rounds that already have a definitive result from the grid.
            if rd['result'] in ('win', 'loss', 'draw', 'bye'):
                continue
            # Skip 'upcoming' rounds that already have opponent info (already enriched).
            if rd['result'] == 'upcoming' and rd.get('opponent_name'):
                continue
            pairing_map = round_pairings.get(rd['round'], {})
            for (w, b), pairing in pairing_map.items():
                if w == pname_norm:
                    rd['opponent_name'] = pairing['black']
                    rd['opponent_elo']  = pairing['black_elo']
                    rd['color']         = 'Blanc'
                    rd['board']         = pairing['board']
                    rd['result']        = _result_from_pairing(
                                             pairing.get('result_raw', ''), True)
                    break
                elif b == pname_norm:
                    rd['opponent_name'] = pairing['white']
                    rd['opponent_elo']  = pairing['white_elo']
                    rd['color']         = 'Noir'
                    rd['board']         = pairing['board']
                    rd['result']        = _result_from_pairing(
                                             pairing.get('result_raw', ''), False)
                    break

    # Merge club info into each player's grid entry.
    # Try key-based lookup first (works when grid key == player list number),
    # then fall back to the stored nr field inside pdata.
    for key, pdata in grid.items():
        nr_val = pdata.get('nr')
        lookup_key = key if isinstance(key, int) and key in players else (
            nr_val if isinstance(nr_val, int) and nr_val in players else None
        )
        if lookup_key is not None:
            pdata.setdefault('club', players[lookup_key].get('club', ''))
            pdata.setdefault('cat',  players[lookup_key].get('cat',  ''))

    # Merge official standings (Pl rank, cat, club) from Action=Cl.
    # This overwrites rank/cat/club with the FFE-published values, where tiebreaks
    # are already resolved, giving a correct per-category and per-club rank in the UI.
    try:
        classement = parse_classement(get_page(f"{base}&Action=Cl"))
        for pdata in grid.values():
            entry = classement.get(_norm(pdata['name']))
            if entry:
                pdata['rank'] = entry['rank']
                if entry.get('cat'):
                    pdata['cat'] = entry['cat']
                if entry.get('club'):
                    pdata.setdefault('club', entry['club'])
    except Exception:
        pass  # classement not yet available (early rounds, not-started)

    # Build name→club from the player list (authoritative source).
    # rd['opponent_name'] is resolved from the grid's rank_to_info, which uses
    # the same name strings as the player list — so a normalised name lookup
    # is reliable and avoids the grid-rank ≠ player-list-number mismatch.
    name_to_club = {_norm(p['name']): p['club']
                    for p in players.values() if p.get('club')}

    # Add opponent_club to each round via name lookup
    for pdata in grid.values():
        for rd in pdata['rounds']:
            rd['opponent_club'] = name_to_club.get(
                _norm(rd.get('opponent_name', '')), ''
            )

    # Determine tournament status
    all_players = list(grid.values())
    non_upcoming = {'win', 'loss', 'draw', 'bye'}
    any_ongoing = any(
        rd['result'] == 'ongoing'
        for p in all_players for rd in p['rounds']
    )
    any_played = any(
        rd['result'] in non_upcoming
        for p in all_players for rd in p['rounds']
    )
    last_round_has_results = num_rounds > 0 and any(
        rd['result'] in non_upcoming
        for p in all_players for rd in p['rounds'] if rd['round'] == num_rounds
    )
    # Tournament is considered started once round 1 pairings are published,
    # even if no game has been played yet.
    round_1_paired = bool(round_pairings.get(1))
    has_activity = any_played or round_1_paired

    if not has_activity:
        status = 'not_started'
    elif any_ongoing:
        status = 'ongoing'
    elif last_round_has_results:
        status = 'finished'
    else:
        status = 'ongoing'
    info['status'] = status
    # Merge dates, address and cadence from the FicheTournoi page
    for key, val in fiche_meta.items():
        info.setdefault(key, val)
        if val and not info.get(key):
            info[key] = val

    return {
        'tournament': info,
        'players': {
            str(nr): {
                'nr': nr,
                'name': data['name'],
                'elo': data['elo'],
                'pts': data.get('pts', 0),
                'club': data.get('club', ''),
                'cat':  data.get('cat',  ''),
                'rank': data.get('rank'),
                'rounds': data['rounds'],
            }
            for nr, data in grid.items()
        },
        'num_rounds': num_rounds,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ascii(s):
    """Lowercase + strip accents: 'Résultat' → 'resultat', 'Éch' → 'ech'."""
    return ''.join(
        c for c in unicodedata.normalize('NFD', s.lower())
        if unicodedata.category(c) != 'Mn'
    )

def _first_direct_text(tag):
    """Return the first direct NavigableString of a BeautifulSoup tag."""
    for child in tag.children:
        if isinstance(child, NavigableString):
            t = child.strip()
            if t:
                return t
    return ''


def _parse_int(text):
    m = re.search(r'(\d+)', str(text))
    return int(m.group(1)) if m else 0


def _parse_score(text):
    """Parse chess score: '8½' → 8.5, '7' → 7.0"""
    text = str(text).strip()
    text = text.replace('\xa0', '').replace('½', '.5').replace(',', '.')
    try:
        return float(text)
    except ValueError:
        return 0.0


def _norm(name):
    """Normalize player name: strip accents, uppercase, collapse spaces.
    Mirrors norm_player_name() in notifications/db.py — keep them in sync."""
    s = unicodedata.normalize('NFD', str(name))
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', s.strip().upper())


def _lookup_player_nr(name, name_to_nr):
    """
    Match a grid player name to a player-list number.
    Keys in name_to_nr are already _norm()-ed.
    Uses exact match first, then substring fuzzy fallback.
    """
    norm = _norm(name)   # accent-stripped, uppercased, spaces collapsed
    if norm in name_to_nr:
        return name_to_nr[norm]
    # Fuzzy fallback: substring inclusion (handles truncated/extended names)
    for pname, nr in name_to_nr.items():
        if norm in pname or pname in norm:
            return nr
    return None


def _fuzzy_pairing(pairings, name_a, name_b, as_white):
    for (w, b), p in pairings.items():
        if as_white:
            if (name_a in w or w in name_a) and (name_b in b or b in name_b):
                return p
        else:
            if (name_b in w or w in name_b) and (name_a in b or b in name_a):
                return p
    return None
