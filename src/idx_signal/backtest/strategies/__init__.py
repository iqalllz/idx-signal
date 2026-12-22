"""Registry of backtest strategies, keyed by name."""

from idx_signal.backtest.strategies.base import Strategy
from idx_signal.backtest.strategies.bollinger import Bollinger
from idx_signal.backtest.strategies.donchian import Donchian
from idx_signal.backtest.strategies.ma_cross import MACross
from idx_signal.backtest.strategies.rsi_reversion import RSIReversion
from idx_signal.backtest.strategies.rsi_weak_market import RSIWeakMarket
from idx_signal.backtest.strategies.volume_spike import VolumeSpike
from idx_signal.backtest.strategies.volume_spike_calm import VolumeSpikeCalm

STRATEGIES: dict[str, type[Strategy]] = {
    cls.name: cls
    for cls in (
        MACross,
        RSIReversion,
        Donchian,
        Bollinger,
        VolumeSpike,
        RSIWeakMarket,
        VolumeSpikeCalm,
    )
}

__all__ = ["STRATEGIES", "Strategy"]
