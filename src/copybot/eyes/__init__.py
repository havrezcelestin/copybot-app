"""« Les yeux » : connecteurs qui lisent les signaux (simulés, fichiers locaux)."""

from __future__ import annotations

from copybot.eyes.base import SignalSource, SourceError
from copybot.eyes.channel_mock import ChannelMockSource
from copybot.eyes.disclosure_mock import DisclosureMockSource
from copybot.eyes.portfolio_mock import PortfolioMockSource


def sources_from_settings(settings) -> list[SignalSource]:
    """Crée les connecteurs dont le fichier est renseigné dans la configuration."""
    src = settings.sources
    sources: list[SignalSource] = []
    if src.channel_file:
        sources.append(ChannelMockSource(src.channel_name, src.channel_file))
    if src.disclosure_file:
        sources.append(
            DisclosureMockSource(
                "disclosure:demo",
                src.disclosure_file,
                copy_notional=src.disclosure_copy_notional,
                partial_sale_pct=src.disclosure_partial_sale_pct,
            )
        )
    if src.portfolio_file:
        sources.append(
            PortfolioMockSource(
                "portfolio:demo",
                src.portfolio_file,
                min_weight_change_pct=src.portfolio_min_weight_change_pct,
                mirror_initial=src.portfolio_mirror_initial,
            )
        )
    return sources


__all__ = [
    "ChannelMockSource",
    "DisclosureMockSource",
    "PortfolioMockSource",
    "SignalSource",
    "SourceError",
    "sources_from_settings",
]
