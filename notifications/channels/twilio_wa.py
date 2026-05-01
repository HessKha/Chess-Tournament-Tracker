"""
Twilio WhatsApp provider — commercial tier.
Uses requests (already a project dependency) — no Twilio SDK needed.
"""
import traceback

import requests
from requests.auth import HTTPBasicAuth

from . import SendResult, WhatsAppProvider

_API = 'https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json'


class TwilioWhatsAppProvider(WhatsAppProvider):
    name = 'twilio'

    def __init__(self, config: dict):
        self._sid   = config.get('twilio_sid', '')
        self._token = config.get('twilio_token', '')
        self._from  = config.get('twilio_wa_from', '')  # e.g. whatsapp:+14155238886

    @property
    def enabled(self) -> bool:
        return bool(self._sid and self._token and self._from)

    def send(self, phone: str, message: str) -> SendResult:
        if not self.enabled:
            return SendResult(False, 'Twilio credentials not configured')
        to = f'whatsapp:{phone}' if not phone.startswith('whatsapp:') else phone
        try:
            url  = _API.format(sid=self._sid)
            resp = requests.post(
                url,
                data={'From': self._from, 'To': to, 'Body': message},
                auth=HTTPBasicAuth(self._sid, self._token),
                timeout=20,
            )
            if resp.status_code in (200, 201):
                sid = resp.json().get('sid', '')
                return SendResult(True, raw_response=sid)
            return SendResult(False,
                              f'HTTP {resp.status_code}: {resp.text[:200]}',
                              resp.text[:500])
        except Exception as exc:
            return SendResult(False, str(exc), traceback.format_exc())
