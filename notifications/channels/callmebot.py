"""
CallMeBot WhatsApp provider — free tier.
Each phone number needs its own API key.
Recipients must self-register: https://www.callmebot.com/blog/free-api-whatsapp-messages/
Rate limit: ~1 message / second.
"""
import traceback
import urllib.parse

import requests

from . import SendResult, WhatsAppProvider

_URL = 'https://api.callmebot.com/whatsapp.php'


class CallMeBotProvider(WhatsAppProvider):
    name = 'callmebot'

    def __init__(self, config: dict):
        self._api_key = config.get('callmebot_api_key', '')

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    def send(self, phone: str, message: str) -> SendResult:
        if not self.enabled:
            return SendResult(False, 'CallMeBot API key not configured')
        try:
            params = {'phone': phone, 'text': message, 'apikey': self._api_key}
            resp = requests.get(_URL, params=params, timeout=15)
            resp.raise_for_status()
            # CallMeBot responds with plain text; success contains 'queued'
            ok = 'queued' in resp.text.lower() or resp.status_code == 200
            if ok:
                return SendResult(True, raw_response=resp.text[:500])
            return SendResult(False,
                              f'Unexpected response: {resp.text[:200]}',
                              resp.text[:500])
        except Exception as exc:
            return SendResult(False, str(exc), traceback.format_exc())
