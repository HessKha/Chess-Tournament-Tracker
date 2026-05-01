"""
Abstract base for WhatsApp providers + SendResult dataclass.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SendResult:
    success: bool
    error: Optional[str] = None
    raw_response: Optional[str] = field(default=None, repr=False)
    permanent: bool = False   # True = configuration error, do not retry → skipped


class WhatsAppProvider(ABC):
    """Abstract WhatsApp delivery provider. Swap via WA_PROVIDER env var."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable provider identifier for logs."""
        ...

    @abstractmethod
    def send(self, phone: str, message: str) -> SendResult:
        """
        Deliver a WhatsApp message to phone (E.164 format).
        Must NOT raise — catch all exceptions internally.
        """
        ...
