"""
Event detection: compare new tournament data against stored snapshots.
Emits 'new_result' and 'new_pairings' events.
Also handles subscription resolution (tournament-specific + watchlist cross-tournois).
"""
import json
from typing import Optional
from . import db as _db

TERMINAL = {'win', 'loss', 'draw', 'bye'}


# ---------------------------------------------------------------------------
# Event detection
# ---------------------------------------------------------------------------

def detect_events(ref: str, new_data: dict, db_path: str) -> list:
    """
    Compare new_data against stored snapshots.
    Returns a list of event dicts (empty on first load — no baseline yet).
    """
    events = []
    players       = new_data.get('players', {})
    num_rounds    = new_data.get('num_rounds', 0)
    tournament_name = new_data.get('tournament', {}).get('name', f'Tournoi {ref}')

    ffe_url = (new_data.get('tournament') or {}).get('results_url') \
              or f'https://www.echecs.asso.fr/Resultats.aspx?URL=Tournois/Id/{ref}/{ref}&Action=Ga'

    for player_nr_str, player in players.items():
        # Skip rank_* players (unmatched in FFE player list, nr=None)
        if not player_nr_str.isdigit():
            continue
        player_nr = int(player_nr_str)
        old = _db.get_snapshot(db_path, ref, player_nr)

        if old is None:
            # First load — no events emitted, baseline will be saved later
            continue

        old_rounds = {r['round']: r for r in old.get('rounds', [])}
        new_rounds = player.get('rounds', [])

        for new_rd in new_rounds:
            rnum     = new_rd['round']
            old_rd   = old_rounds.get(rnum)
            old_result = old_rd['result'] if old_rd else 'upcoming'
            new_result = new_rd['result']

            # Score from completed rounds before this round
            pts_before = sum(
                1.0 if r['result'] in ('win', 'bye') else 0.5 if r['result'] == 'draw' else 0.0
                for r in player.get('rounds', [])
                if r['result'] in TERMINAL and r['round'] < rnum
            )

            base = {
                'ref':             ref,
                'tournament_name': tournament_name,
                'num_rounds':      num_rounds,
                'ffe_url':         ffe_url,
                'player_nr':       player_nr,
                'player_name':     player.get('name', ''),
                'player_elo':      player.get('elo', 0),
                'player_club':     player.get('club', ''),
                'round':           rnum,
                'pts_before':      pts_before,
                'opponent_name':   new_rd.get('opponent_name', ''),
                'opponent_elo':    new_rd.get('opponent_elo', 0),
                'opponent_club':   new_rd.get('opponent_club', ''),
                'color':           new_rd.get('color'),
                'board':           new_rd.get('board'),
            }

            # ── new_result ──────────────────────────────────────
            if old_result in {'ongoing', 'upcoming'} and new_result in TERMINAL:
                events.append({
                    **base,
                    'type':      'new_result',
                    'result':    new_result,
                    'pts_after': player.get('pts', 0),
                })

            # ── new_pairings ────────────────────────────────────
            # was_unpaired: no opponent stored in the previous snapshot
            was_unpaired = (
                old_rd is None or
                not old_rd.get('opponent_name')
            )
            # is_now_paired: opponent is known — includes 'ongoing' because
            # FFE often publishes pairings at round start (game already in progress)
            is_now_paired = (
                new_result in {'upcoming', 'ongoing'} and bool(new_rd.get('opponent_name'))
            )
            if was_unpaired and is_now_paired:
                events.append({
                    **base,
                    'type': 'new_pairings',
                })

    return events


def update_snapshots(ref: str, new_data: dict, db_path: str) -> None:
    """Persist current player round states for future diffs."""
    players    = new_data.get('players', {})
    num_rounds = new_data.get('num_rounds', 0)
    for player_nr_str, player in players.items():
        if not player_nr_str.isdigit():
            continue  # Skip rank_* players (no integer nr)
        player_nr   = int(player_nr_str)
        rounds_json = json.dumps(player.get('rounds', []))
        _db.upsert_snapshot(db_path, ref, player_nr, rounds_json, num_rounds)


# ---------------------------------------------------------------------------
# Subscription resolution
# ---------------------------------------------------------------------------

def resolve_recipients_for_event(event: dict, subscriptions: list,
                                 db_path: str) -> list:
    """
    Given an event and candidate subscriptions, return
    [(recipient_id, channel, subscription_id)] tuples after applying all filters.
    """
    player_name_norm = _db.norm_player_name(event['player_name'])
    player_nr        = event['player_nr']
    ref              = event['ref']
    result_list      = []

    for sub in subscriptions:
        # ── Player match ─────────────────────────────────────
        if sub['watchlist_id']:
            # Cross-tournament: match by normalised name
            wl_names = _db.get_watchlist_names(db_path, sub['watchlist_id'])
            if player_name_norm not in wl_names:
                continue
            # Optional tournament filter on watchlist subscription
            if sub['tournament_ref'] and sub['tournament_ref'] != ref:
                continue
        else:
            # Tournament-specific
            if sub['tournament_ref'] != ref:
                continue
            if sub['player_nrs']:
                try:
                    allowed_nrs = set(json.loads(sub['player_nrs']))
                    if player_nr not in allowed_nrs:
                        continue
                except (json.JSONDecodeError, TypeError):
                    pass  # malformed JSON → treat as "all players"

        # ── Expand to individual recipients ──────────────────
        channels   = [c.strip() for c in (sub['channels'] or 'email,whatsapp').split(',')]
        recipients = _expand_recipients(sub, db_path)

        for rid in recipients:
            for ch in channels:
                result_list.append((rid, ch, sub['id']))

    return result_list


def _expand_recipients(sub: dict, db_path: str) -> list:
    """Resolve recipient IDs from a subscription (direct or via list)."""
    if sub['recipient_id']:
        return [sub['recipient_id']]
    if sub['list_id']:
        with _db._conn(db_path) as con:
            rows = con.execute(
                "SELECT recipient_id FROM list_members WHERE list_id = ?",
                (sub['list_id'],)
            ).fetchall()
            return [r['recipient_id'] for r in rows]
    return []
