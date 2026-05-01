"""
Notification queue: enqueue with deduplication, flush with retry.
No daemon threads — flushed synchronously on each refresh call.
"""
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import db as _db
from .events import resolve_recipients_for_event
from .templates import render as _render
from .channels.email_ch import EmailChannel
from .channels.callmebot import CallMeBotProvider
from .channels.twilio_wa import TwilioWhatsAppProvider
from .channels import SendResult


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _next_attempt_at(attempts: int, base_secs: int) -> str:
    delay = base_secs * (2 ** attempts)
    return (
        datetime.now(timezone.utc) + timedelta(seconds=delay)
    ).strftime('%Y-%m-%d %H:%M:%S')


def make_dedup_hash(event: dict, recipient_id: int, channel: str) -> str:
    """
    SHA-256 of (type, ref, player_nr, round, result, recipient, channel).
    If result changes (e.g. win → draw via correction), hash differs → re-notified.
    """
    key = {
        'type':      event['type'],
        'ref':       event['ref'],
        'player_nr': event['player_nr'],
        'round':     event['round'],
        'result':    event.get('result', ''),   # '' for new_pairings
        'recipient': recipient_id,
        'channel':   channel,
    }
    return hashlib.sha256(
        json.dumps(key, sort_keys=True).encode()
    ).hexdigest()


def _get_wa_provider(config: dict):
    p = config.get('wa_provider', 'none')
    if p == 'callmebot':
        return CallMeBotProvider(config)
    if p == 'twilio':
        return TwilioWhatsAppProvider(config)
    return None


# ---------------------------------------------------------------------------
# Enqueue
# ---------------------------------------------------------------------------

def enqueue_for_subscriptions(events: list, config: dict) -> int:
    """
    For each event, resolve matching subscriptions and enqueue notifications.
    INSERT OR IGNORE ensures deduplication.
    Returns number of newly inserted items.
    """
    db_path  = config['db_path']
    inserted = 0

    for event in events:
        event_type   = event['type']
        ref          = event['ref']
        payload_json = json.dumps(event)

        subs = _db.get_active_subscriptions_for_event(db_path, event_type, ref)
        targets = resolve_recipients_for_event(event, subs, db_path)

        for (recipient_id, channel, sub_id) in targets:
            rec = _db.get_recipient(db_path, recipient_id)
            if not rec or not rec.get('active'):
                continue

            h  = make_dedup_hash(event, recipient_id, channel)
            ok = _db.insert_queue_item(
                db_path,
                dedup_hash=h,
                subscription_id=sub_id,
                recipient_id=recipient_id,
                channel=channel,
                tournament_ref=ref,
                event_type=event_type,
                player_nr=event['player_nr'],
                player_name=event.get('player_name', ''),
                payload_json=payload_json,
            )
            if ok:
                inserted += 1

    return inserted


# ---------------------------------------------------------------------------
# Flush / retry
# ---------------------------------------------------------------------------

def flush_pending(config: dict) -> dict:
    """
    Attempt delivery of all pending queue items whose next_attempt_at <= now.
    Returns {'sent': int, 'failed': int, 'skipped': int}.
    """
    db_path     = config['db_path']
    max_retries = config.get('max_retries', 5)
    retry_base  = config.get('retry_base_secs', 60)
    stats       = {'sent': 0, 'failed': 0, 'skipped': 0}

    email_ch = EmailChannel(config)
    wa_prov  = _get_wa_provider(config)
    now      = _now_utc()

    rows = _db.get_pending_queue(db_path, up_to=now)
    if not rows:
        return stats

    for row in rows:
        # ── Max retries exceeded ──────────────────────────────
        if row['attempts'] >= max_retries:
            _db.update_queue_item(db_path, row['id'],
                                  status='failed',
                                  last_error='max retries exceeded')
            _db.insert_history(db_path, row, 'failed', 'max retries exceeded')
            _db.append_log(db_path, 'ERROR', 'queue',
                           f"Queue#{row['id']} definitively failed after {max_retries} retries")
            stats['failed'] += 1
            continue

        # ── Resolve recipient ─────────────────────────────────
        recipient = _db.get_recipient(db_path, row['recipient_id'])
        if not recipient:
            _db.update_queue_item(db_path, row['id'], status='skipped',
                                  last_error='recipient not found')
            stats['skipped'] += 1
            continue

        # ── Render message ────────────────────────────────────
        try:
            event    = json.loads(row['payload_json'])
            rendered = _render(row['event_type'], row['channel'], event, db_path)
        except Exception as exc:
            _db.update_queue_item(db_path, row['id'], status='failed',
                                  last_error=f'Template error: {exc}')
            _db.append_log(db_path, 'ERROR', 'queue',
                           f"Queue#{row['id']} template error: {exc}")
            stats['failed'] += 1
            continue

        # ── Dispatch ──────────────────────────────────────────
        result = _dispatch(row['channel'], recipient, rendered, email_ch, wa_prov)

        if result.success:
            _db.update_queue_item(db_path, row['id'],
                                  status='sent', sent_at=_now_utc())
            _db.insert_history(db_path, row, 'sent')
            _db.append_log(
                db_path, 'INFO', 'queue',
                f"Sent {row['channel']} → {recipient['name']} "
                f"({row['event_type']}, player#{row['player_nr']}, "
                f"Rd{json.loads(row['payload_json']).get('round','?')})"
            )
            stats['sent'] += 1

        elif result.permanent:
            # Configuration error — skip immediately, no retry
            _db.update_queue_item(db_path, row['id'],
                                  status='skipped',
                                  last_error=result.error)
            _db.insert_history(db_path, row, 'skipped', result.error)
            _db.append_log(
                db_path, 'WARN', 'queue',
                f"Queue#{row['id']} skipped (permanent): {result.error}"
            )
            stats['skipped'] += 1

        else:
            new_attempts = row['attempts'] + 1
            next_at = _next_attempt_at(new_attempts, retry_base)
            _db.update_queue_item(db_path, row['id'],
                                  status='pending',
                                  attempts=new_attempts,
                                  next_attempt_at=next_at,
                                  last_error=result.error)
            _db.append_log(
                db_path, 'WARN', 'queue',
                f"Queue#{row['id']} attempt {new_attempts} failed: {result.error}",
                result.raw_response
            )
            stats['failed'] += 1

    return stats


def _dispatch(channel: str, recipient: dict, rendered: dict,
              email_ch: EmailChannel, wa_prov) -> SendResult:
    if channel == 'email':
        to_addr = recipient.get('email', '')
        if not to_addr:
            # Permanent: recipient has no email address — skip immediately, no retry
            return SendResult(False, 'Aucune adresse email pour ce destinataire', permanent=True)
        return email_ch.send(
            to_addr,
            subject=rendered.get('subject') or '[FFE] Notification',
            html_body=rendered['body'],
        )
    elif channel == 'whatsapp':
        phone = recipient.get('whatsapp', '')
        if not phone:
            # Permanent: recipient has no WhatsApp number — skip immediately, no retry
            return SendResult(False, 'Aucun numéro WhatsApp pour ce destinataire', permanent=True)
        if wa_prov is None:
            # Permanent: provider not configured in .env
            return SendResult(False, 'Provider WhatsApp non configuré (WA_PROVIDER dans .env)', permanent=True)
        return wa_prov.send(phone, rendered['body'])
    return SendResult(False, f'Canal inconnu : {channel}', permanent=True)
