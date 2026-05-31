"""
Message template rendering.
Priority: DB override → file-based Jinja2 template.
"""
import os
from typing import Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import db as _db

_TEMPLATE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'templates', 'notif'
)

_jinja_html = Environment(
    loader=FileSystemLoader(_TEMPLATE_DIR),
    autoescape=select_autoescape(['html']),
    trim_blocks=True,
    lstrip_blocks=True,
)
_jinja_text = Environment(
    loader=FileSystemLoader(_TEMPLATE_DIR),
    autoescape=False,
    trim_blocks=True,
    lstrip_blocks=True,
)

_FILE_MAP = {
    ('new_result',   'email'):    'new_result_email.html',
    ('new_result',   'whatsapp'): 'new_result_wa.txt',
    ('new_pairings', 'email'):    'new_pairings_email.html',
    ('new_pairings', 'whatsapp'): 'new_pairings_wa.txt',
}

_DEFAULT_SUBJECTS = {
    'new_result':   '[FFE-T] - {{ ref }} Résultat Rd{{ round }} — {{ player_name }} : {{ result|upper }}',
    'new_pairings': '[FFE-T] - {{ ref }} Appariements Rd{{ round }} — {{ player_name }} vs {{ opponent_name }}',
}

_RESULT_FR = {
    'win':  'Gagné ✓',
    'loss': 'Perdu ✗',
    'draw': 'Nul ½',
    'bye':  'Exempt',
}


def _build_ctx(event: dict) -> dict:
    ctx = dict(event)
    ctx['result_fr'] = _RESULT_FR.get(event.get('result', ''), event.get('result', ''))
    ctx.setdefault('pts_after',  0)
    ctx.setdefault('pts_before', 0)
    ctx.setdefault('ffe_url', f"https://www.echecs.asso.fr/Resultats.aspx?URL=Tournois/Id/{event.get('ref','')}/{event.get('ref','')}&Action=Ga")
    ctx.setdefault('opponent_name', '')
    ctx.setdefault('opponent_elo', 0)
    ctx.setdefault('opponent_club', '')
    ctx.setdefault('color', '')
    ctx.setdefault('board', '')
    return ctx


def render(event_type: str, channel: str, event: dict,
           db_path: Optional[str] = None) -> dict:
    """
    Render notification content for event + channel.
    Returns {'subject': str|None, 'body': str}.
    """
    ctx     = _build_ctx(event)
    is_html = (channel == 'email')
    env     = _jinja_html if is_html else _jinja_text

    # ── Try DB override first ───────────────────────────────
    if db_path:
        tpl = _db.get_template(db_path, event_type, channel)
        if tpl:
            try:
                body = env.from_string(tpl['body']).render(**ctx)
                subj = None
                if tpl.get('subject'):
                    subj = _jinja_text.from_string(tpl['subject']).render(**ctx)
                return {'subject': subj, 'body': body}
            except Exception:
                pass  # Fall through to file template

    # ── File-based template ─────────────────────────────────
    fname = _FILE_MAP.get((event_type, channel))
    body  = f"[FFE] {event_type} — {event.get('player_name', '')} Rd{event.get('round', '?')}"
    if fname:
        try:
            body = env.get_template(fname).render(**ctx)
        except Exception:
            pass

    subj = None
    if channel == 'email' and event_type in _DEFAULT_SUBJECTS:
        try:
            subj = _jinja_text.from_string(
                _DEFAULT_SUBJECTS[event_type]
            ).render(**ctx)
        except Exception:
            subj = f'[FFE] Notification — {event.get("player_name", "")}'

    return {'subject': subj, 'body': body}
