"""
Email channel using Python stdlib smtplib.
Supports STARTTLS (port 587, default) and SSL (port 465).
"""
import smtplib
import ssl
import traceback
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from . import SendResult


class EmailChannel:
    """SMTP email delivery. Sends HTML with optional plain-text fallback."""

    def __init__(self, config: dict):
        self._host    = config.get('smtp_host', '')
        self._port    = int(config.get('smtp_port', 587))
        self._user    = config.get('smtp_user', '')
        self._pwd     = config.get('smtp_password', '')
        self._from    = config.get('smtp_from', '') or self._user
        self._use_tls = config.get('smtp_use_tls', True)

    @property
    def enabled(self) -> bool:
        return bool(self._host and self._user and self._pwd)

    def send(self, to_addr: str, subject: str, html_body: str,
             text_body: str = '') -> SendResult:
        if not self.enabled:
            return SendResult(False, 'Email channel not configured (missing SMTP credentials)')
        if not to_addr:
            return SendResult(False, 'No recipient email address')
        try:
            msg = MIMEMultipart('alternative')
            msg['Subject'] = subject
            msg['From']    = self._from
            msg['To']      = to_addr

            if text_body:
                msg.attach(MIMEText(text_body, 'plain', 'utf-8'))
            msg.attach(MIMEText(html_body, 'html', 'utf-8'))

            ctx = ssl.create_default_context()
            if self._port == 465:
                with smtplib.SMTP_SSL(self._host, self._port, context=ctx) as srv:
                    srv.login(self._user, self._pwd)
                    srv.sendmail(self._from, to_addr, msg.as_string())
            else:
                with smtplib.SMTP(self._host, self._port) as srv:
                    if self._use_tls:
                        srv.starttls(context=ctx)
                    srv.login(self._user, self._pwd)
                    srv.sendmail(self._from, to_addr, msg.as_string())

            return SendResult(True)
        except Exception as exc:
            return SendResult(False, str(exc), traceback.format_exc())
