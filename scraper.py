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
            players[nr] = {'nr': nr, 'name': name, 'elo': elo, 'elo_raw': elo_raw, 'club': club}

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
    name_to_nr = {v['name'].upper(): k for k, v in players.items()}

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

        grid[key] = {'nr': nr, 'name': name, 'elo': elo, 'pts': pts, 'rounds': rounds}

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
    """
    pairings = {}
    header = soup.find('tr', class_='papi_liste_t')
    if not header:
        return pairings

    for cls in ('papi_liste_f', 'papi_liste_c'):
        for row in soup.find_all('tr', class_=cls):
            cells = row.find_all('td', recursive=False)
            if len(cells) < 6:
                continue
            board_txt = cells[0].get_text(strip=True)
            if not board_txt.isdigit():
                continue
            board     = int(board_txt)
            white     = cells[2].get_text(strip=True)
            white_elo = _parse_int(cells[3].get_text(strip=True))
            result    = cells[4].get_text(strip=True)
            black     = cells[5].get_text(strip=True)
            black_elo = _parse_int(cells[6].get_text(strip=True)) if len(cells) > 6 else 0

            key = (_norm(white), _norm(black))
            pairings[key] = {
                'board': board, 'result_raw': result,
                'white': white, 'black': black,
                'white_elo': white_elo, 'black_elo': black_elo,
            }

    return pairings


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
    # Return minimal data immediately to avoid HTTP 404 errors.
    if not has_results_link:
        return {
            'tournament': {
                'ref': str(ref), 'name': fiche_name, 'rounds': 0,
                'status': 'not_started', **fiche_meta,
            },
            'players': {},
            'num_rounds': 0,
        }

    base = f"{BASE_URL}/Resultats.aspx?URL={path}"

    # Grid first (also used for tournament name)
    grid_soup = get_page(f"{base}&Action=Ga")
    info = get_tournament_info(grid_soup, ref)

    # Players list
    players = parse_players_list(get_page(f"{base}&Action=Ls"))

    # Grid data
    grid, num_rounds = parse_grid(grid_soup, players)

    if num_rounds > info.get('rounds', 0):
        info['rounds'] = num_rounds

    # Round pairings (board numbers)
    round_pairings = {}
    for rnd in range(1, num_rounds + 1):
        try:
            rp = parse_round_pairings(get_page(f"{base}&Action={rnd:02d}"))
            round_pairings[rnd] = rp
        except Exception:
            round_pairings[rnd] = {}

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
    if num_rounds == 0 or not all_players or not any_played:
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
                'rounds': data['rounds'],
            }
            for nr, data in grid.items()
        },
        'num_rounds': num_rounds,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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
    return re.sub(r'\s+', ' ', str(name).strip().upper())


def _lookup_player_nr(name, name_to_nr):
    norm = name.upper()
    if norm in name_to_nr:
        return name_to_nr[norm]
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
