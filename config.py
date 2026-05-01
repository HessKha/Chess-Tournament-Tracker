"""
Notification module configuration.
Reads from .env file (optional) and environment variables.
All notification features are disabled if credentials are absent — the app works normally.
"""
import os
from dotenv import load_dotenv

load_dotenv()


def _bool(key, default='false'):
    return os.getenv(key, default).lower() in ('1', 'true', 'yes')


CONFIG = {
    # Database
    'db_path':           os.getenv('NOTIF_DB_PATH', 'notifications.db'),

    # Email — SMTP
    'smtp_host':         os.getenv('SMTP_HOST', ''),
    'smtp_port':         int(os.getenv('SMTP_PORT', '587')),
    'smtp_user':         os.getenv('SMTP_USER', ''),
    'smtp_password':     os.getenv('SMTP_PASSWORD', ''),
    'smtp_from':         os.getenv('SMTP_FROM', ''),
    'smtp_use_tls':      _bool('SMTP_USE_TLS', 'true'),

    # WhatsApp provider
    'wa_provider':       os.getenv('WA_PROVIDER', 'none'),  # callmebot | twilio | none
    'callmebot_api_key': os.getenv('CALLMEBOT_API_KEY', ''),
    'twilio_sid':        os.getenv('TWILIO_ACCOUNT_SID', ''),
    'twilio_token':      os.getenv('TWILIO_AUTH_TOKEN', ''),
    'twilio_wa_from':    os.getenv('TWILIO_WA_FROM', ''),

    # Retry behaviour
    'max_retries':       int(os.getenv('NOTIF_MAX_RETRIES', '5')),
    'retry_base_secs':   int(os.getenv('NOTIF_RETRY_BASE_SECS', '60')),

    # Pipeline
    'flush_on_refresh':  _bool('NOTIF_FLUSH_ON_REFRESH', 'true'),
}
