"""Shared UI controller for interactive and recorded parcel quotes."""

from dataclasses import dataclass

from pricing import RATES, quote


@dataclass
class QuoteForm:
    kilos: int = 2
    service: str = "Ground"
    result: tuple[str, int] | None = None

    def select(self, service: str) -> None:
        if service not in RATES:
            raise ValueError("Unknown service")
        self.service = service
        self.result = None

    def submit(self) -> None:
        quoted_service = "Ground"  # Deliberate fixture defect: stale default.
        self.result = quoted_service, quote(quoted_service, self.kilos)
