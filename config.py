"""
Notification module configuration.
Reads from .env file (optional) and environment variables.
All notification features are disabled if credentials are absent — the app works normally.
"""
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv not installed — environment variables used as-is

# Base directory = folder containing this file (absolute, stable across working dirs)
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _bool(key, default='false'):
    return os.getenv(key, default).lower() in ('1', 'true', 'yes')


CONFIG = {
    # Database — absolute path so the file is always found regardless of CWD
    'db_path':           os.getenv('NOTIF_DB_PATH',
                             os.path.join(_BASE_DIR, 'notifications.db')),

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
