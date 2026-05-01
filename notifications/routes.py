"""
Flask Blueprint: all notification API routes under /api/notif.
"""
import json
import time
from typing import Optional

from flask import Blueprint, jsonify, request

from . import db as _db
from .queue import enqueue_for_subscriptions, flush_pending, make_dedup_hash
from .templates import render as _render_tpl
from .channels.email_ch import EmailChannel
from .channels.callmebot import CallMeBotProvider
from .channels.twilio_wa import TwilioWhatsAppProvider

notif_bp = Blueprint('notif', __name__, url_prefix='/api/notif')

_cfg: dict = {}


def _init_routes_config(config: dict) -> None:
    global _cfg
    _cfg = config


def _db_path() -> str:
    return _cfg.get('db_path', 'notifications.db')


def _ok():
    return jsonify({'ok': True})


def _err(msg: str, code: int = 400):
    return jsonify({'error': msg}), code


def _get_wa_provider():
    p = _cfg.get('wa_provider', 'none')
    if p == 'callmebot': return CallMeBotProvider(_cfg)
    if p == 'twilio':    return TwilioWhatsAppProvider(_cfg)
    return None


# ── Recipients ──────────────────────────────────────────────────────────────

@notif_bp.route('/recipients', methods=['GET'])
def list_recipients():
    return jsonify(_db.get_recipients(_db_path()))


@notif_bp.route('/recipients', methods=['POST'])
def create_recipient():
    body     = request.get_json(force=True) or {}
    name     = (body.get('name') or '').strip()
    email    = (body.get('email') or '').strip() or None
    whatsapp = (body.get('whatsapp') or '').strip() or None

    if not name:
        return _err('name required')
    if email and not _db.validate_email(email):
        return _err(f'Format email invalide : {email}')
    if whatsapp and not _db.validate_phone(whatsapp):
        return _err(f'Format téléphone invalide (E.164 requis, ex: +33612345678)')
    if not email and not whatsapp:
        return _err('Au moins un contact requis (email ou whatsapp)')

    try:
        rid = _db.create_recipient(_db_path(), name, email, whatsapp)
        return jsonify({'id': rid, 'ok': True}), 201
    except Exception as e:
        return _err(str(e))


@notif_bp.route('/recipients/<int:rid>', methods=['PUT'])
def update_recipient(rid):
    body   = request.get_json(force=True) or {}
    fields = {k: v for k, v in body.items()
              if k in ('name', 'email', 'whatsapp', 'active')}
    if 'email' in fields and fields['email'] and not _db.validate_email(fields['email']):
        return _err('Format email invalide')
    if 'whatsapp' in fields and fields['whatsapp'] and not _db.validate_phone(fields['whatsapp']):
        return _err('Format téléphone invalide (E.164 requis)')
    try:
        _db.update_recipient(_db_path(), rid, **fields)
        return _ok()
    except Exception as e:
        return _err(str(e))


@notif_bp.route('/recipients/<int:rid>', methods=['DELETE'])
def delete_recipient(rid):
    _db.delete_recipient(_db_path(), rid)
    return _ok()


@notif_bp.route('/recipients/<int:rid>/validate', methods=['POST'])
def validate_recipient(rid):
    body    = request.get_json(force=True) or {}
    channel = body.get('channel', '')
    if channel not in ('email', 'whatsapp'):
        return _err('channel doit être "email" ou "whatsapp"')

    rec = _db.get_recipient(_db_path(), rid)
    if not rec:
        return _err('Destinataire introuvable', 404)

    # Build a minimal test event
    test_event = {
        'type': 'new_result', 'ref': 'TEST',
        'tournament_name': 'Test FFE Notifications',
        'num_rounds': 5, 'player_nr': 1,
        'player_name': rec['name'], 'player_elo': 1500,
        'player_club': '', 'round': 1,
        'result': 'win', 'pts_after': 1.0,
        'opponent_name': 'Adversaire Test', 'opponent_elo': 1480,
        'opponent_club': '', 'color': 'Blanc', 'board': 1,
    }
    rendered = _render_tpl('new_result', channel, test_event, _db_path())

    if channel == 'email':
        result = EmailChannel(_cfg).send(
            rec['email'],
            rendered.get('subject') or '[FFE] Test notification',
            rendered['body']
        )
    else:
        wa = _get_wa_provider()
        if wa is None:
            return _err('Provider WhatsApp non configuré')
        result = wa.send(rec['whatsapp'], rendered['body'])

    if result.success:
        if channel == 'email':
            _db.update_recipient(_db_path(), rid, email_valid=1)
        else:
            _db.update_recipient(_db_path(), rid, wa_valid=1)
        return jsonify({'ok': True, 'message': 'Message test envoyé ✓'})
    return _err(f'Échec envoi test : {result.error}')


# ── Lists ───────────────────────────────────────────────────────────────────

@notif_bp.route('/lists', methods=['GET'])
def list_lists():
    return jsonify(_db.get_lists(_db_path()))


@notif_bp.route('/lists', methods=['POST'])
def create_list():
    body = request.get_json(force=True) or {}
    name = (body.get('name') or '').strip()
    if not name:
        return _err('name required')
    try:
        lid = _db.create_list(_db_path(), name)
        return jsonify({'id': lid, 'ok': True}), 201
    except Exception as e:
        return _err(str(e))


@notif_bp.route('/lists/<int:lid>', methods=['PUT'])
def update_list(lid):
    body = request.get_json(force=True) or {}
    _db.update_list(_db_path(), lid,
                    name=body.get('name'),
                    member_ids=body.get('member_ids'))
    return _ok()


@notif_bp.route('/lists/<int:lid>', methods=['DELETE'])
def delete_list(lid):
    _db.delete_list(_db_path(), lid)
    return _ok()


# ── Watchlists ──────────────────────────────────────────────────────────────

@notif_bp.route('/watchlists', methods=['GET'])
def list_watchlists():
    return jsonify(_db.get_watchlists(_db_path()))


@notif_bp.route('/watchlists', methods=['POST'])
def create_watchlist():
    body = request.get_json(force=True) or {}
    name = (body.get('name') or '').strip()
    if not name:
        return _err('name required')
    try:
        wid = _db.create_watchlist(_db_path(), name)
        return jsonify({'id': wid, 'ok': True}), 201
    except Exception as e:
        return _err(str(e))


@notif_bp.route('/watchlists/<int:wid>', methods=['PUT'])
def update_watchlist(wid):
    body = request.get_json(force=True) or {}
    _db.update_watchlist(_db_path(), wid,
                         name=body.get('name'),
                         entries=body.get('entries'))
    return _ok()


@notif_bp.route('/watchlists/<int:wid>', methods=['DELETE'])
def delete_watchlist(wid):
    _db.delete_watchlist(_db_path(), wid)
    return _ok()


@notif_bp.route('/watchlists/<int:wid>/entries', methods=['POST'])
def add_watchlist_entry(wid):
    body        = request.get_json(force=True) or {}
    player_name = (body.get('player_name') or '').strip()
    if not player_name:
        return _err('player_name required')
    _db.add_watchlist_entry(_db_path(), wid, player_name)
    return _ok()


@notif_bp.route('/watchlists/<int:wid>/entries/<path:player_name>', methods=['DELETE'])
def delete_watchlist_entry(wid, player_name):
    _db.delete_watchlist_entry(_db_path(), wid, player_name)
    return _ok()


# ── Subscriptions ───────────────────────────────────────────────────────────

@notif_bp.route('/subscriptions', methods=['GET'])
def list_subscriptions():
    ref = request.args.get('ref')
    wid = request.args.get('watchlist_id', type=int)
    return jsonify(_db.get_subscriptions(_db_path(), tournament_ref=ref, watchlist_id=wid))


@notif_bp.route('/subscriptions', methods=['POST'])
def create_subscription():
    body           = request.get_json(force=True) or {}
    event_type     = body.get('event_type', '')
    recipient_id   = body.get('recipient_id')
    list_id        = body.get('list_id')
    tournament_ref = body.get('tournament_ref') or None
    player_nrs     = body.get('player_nrs')     # list of ints or None
    watchlist_id   = body.get('watchlist_id')
    channels       = body.get('channels', 'email,whatsapp')

    if event_type not in ('new_result', 'new_pairings', 'all'):
        return _err('event_type doit être new_result, new_pairings ou all')
    if not recipient_id and not list_id:
        return _err('recipient_id ou list_id requis')
    if not tournament_ref and not watchlist_id:
        return _err('tournament_ref ou watchlist_id requis')

    # Normalize channels string
    if isinstance(channels, list):
        channels = ','.join(channels)

    try:
        sid = _db.create_subscription(
            _db_path(), event_type,
            recipient_id=int(recipient_id) if recipient_id else None,
            list_id=int(list_id) if list_id else None,
            tournament_ref=tournament_ref,
            player_nrs=player_nrs,
            watchlist_id=int(watchlist_id) if watchlist_id else None,
            channels=channels,
        )
        return jsonify({'id': sid, 'ok': True}), 201
    except Exception as e:
        return _err(str(e))


@notif_bp.route('/subscriptions/<int:sid>', methods=['PUT'])
def update_subscription(sid):
    body = request.get_json(force=True) or {}
    # Serialize player_nrs list → JSON string (same as create_subscription does)
    if 'player_nrs' in body:
        pnrs = body['player_nrs']
        body['player_nrs'] = json.dumps(pnrs) if pnrs else None
    _db.update_subscription(_db_path(), sid, **body)
    return _ok()


@notif_bp.route('/subscriptions/<int:sid>', methods=['DELETE'])
def delete_subscription(sid):
    _db.delete_subscription(_db_path(), sid)
    return _ok()


# ── Templates ───────────────────────────────────────────────────────────────

@notif_bp.route('/templates', methods=['GET'])
def list_templates():
    return jsonify(_db.get_templates(_db_path()))


@notif_bp.route('/templates/<event_type>/<channel>', methods=['PUT'])
def upsert_template(event_type, channel):
    body      = request.get_json(force=True) or {}
    body_text = body.get('body', '')
    if not body_text:
        return _err('body required')
    _db.upsert_template(_db_path(), event_type, channel,
                        body=body_text, subject=body.get('subject'))
    return _ok()


@notif_bp.route('/templates/<event_type>/<channel>', methods=['DELETE'])
def delete_template(event_type, channel):
    _db.delete_template(_db_path(), event_type, channel)
    return _ok()


@notif_bp.route('/templates/preview', methods=['POST'])
def preview_template():
    body       = request.get_json(force=True) or {}
    event_type = body.get('event_type', 'new_result')
    channel    = body.get('channel', 'whatsapp')
    sample     = body.get('sample_data') or {
        'type': event_type, 'ref': '70439',
        'tournament_name': 'Championnat FFE 2025',
        'num_rounds': 7, 'player_nr': 1,
        'player_name': 'DUPONT Jean', 'player_elo': 1850,
        'player_club': 'Nice Échecs', 'round': 3,
        'result': 'win', 'pts_after': 2.5,
        'opponent_name': 'MARTIN Paul', 'opponent_elo': 1780,
        'opponent_club': 'AS Monaco', 'color': 'Blanc', 'board': 5,
    }
    rendered = _render_tpl(event_type, channel, sample, _db_path())
    return jsonify(rendered)


# ── Queue ───────────────────────────────────────────────────────────────────

@notif_bp.route('/queue', methods=['GET'])
def list_queue():
    status = request.args.get('status', 'all')
    return jsonify(_db.get_pending_queue(_db_path(), status_filter=status))


@notif_bp.route('/queue/flush', methods=['POST'])
def flush_queue():
    stats = flush_pending(_cfg)
    return jsonify(stats)


@notif_bp.route('/queue/<int:item_id>', methods=['DELETE'])
def cancel_queue_item(item_id):
    _db.delete_queue_item(_db_path(), item_id)
    return _ok()


# ── History ─────────────────────────────────────────────────────────────────

@notif_bp.route('/history', methods=['GET'])
def list_history():
    ref    = request.args.get('ref')
    limit  = request.args.get('limit',  50, type=int)
    offset = request.args.get('offset',  0, type=int)
    return jsonify(_db.get_history(_db_path(), tournament_ref=ref,
                                   limit=limit, offset=offset))


# ── Manual send ─────────────────────────────────────────────────────────────

@notif_bp.route('/send/manual', methods=['POST'])
def manual_send():
    body           = request.get_json(force=True) or {}
    tournament_ref = body.get('tournament_ref', '')
    event_type     = body.get('event_type', 'new_result')
    player_nr      = int(body.get('player_nr', 0))
    recipient_ids  = body.get('recipient_ids', [])
    channels       = body.get('channels', ['email', 'whatsapp'])
    payload        = body.get('payload', {})

    if not tournament_ref or not recipient_ids:
        return _err('tournament_ref and recipient_ids required')

    event = {
        'type': event_type, 'ref': tournament_ref,
        'tournament_name': payload.get('tournament_name', f'Tournoi {tournament_ref}'),
        'num_rounds':      payload.get('num_rounds', 0),
        'player_nr':       player_nr,
        'player_name':     payload.get('player_name', f'Joueur #{player_nr}'),
        'player_elo':      payload.get('player_elo', 0),
        'player_club':     payload.get('player_club', ''),
        'round':           payload.get('round', 1),
        'result':          payload.get('result', 'win'),
        'pts_after':       payload.get('pts_after', 0),
        'opponent_name':   payload.get('opponent_name', ''),
        'opponent_elo':    payload.get('opponent_elo', 0),
        'opponent_club':   payload.get('opponent_club', ''),
        'color':           payload.get('color'),
        'board':           payload.get('board'),
    }
    payload_json = json.dumps(event)
    db_path      = _db_path()
    queued       = 0

    for rid in recipient_ids:
        for ch in channels:
            h = make_dedup_hash(event, int(rid), ch)
            # Manual sends bypass dedup by appending a timestamp suffix
            h_manual = h + f'_manual_{int(time.time())}'
            ok = _db.insert_queue_item(
                db_path,
                dedup_hash=h_manual,
                subscription_id=None,
                recipient_id=int(rid),
                channel=ch,
                tournament_ref=tournament_ref,
                event_type=event_type,
                player_nr=player_nr,
                player_name=event['player_name'],
                payload_json=payload_json,
            )
            if ok:
                queued += 1

    return jsonify({'queued': queued})


# ── Logs ────────────────────────────────────────────────────────────────────

@notif_bp.route('/logs', methods=['GET'])
def list_logs():
    level = request.args.get('level')
    limit = request.args.get('limit', 100, type=int)
    return jsonify(_db.get_logs(_db_path(), level=level, limit=limit))
