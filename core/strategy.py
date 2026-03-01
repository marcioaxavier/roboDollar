# -*- coding: utf-8 -*-
"""
strategy.py — definição da estratégia base (S2_AGR_1x3) e utilitários
"""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional, Dict, Any

from . import constants as C


@dataclass
class Strategy:
    """
    Representa o estado de uma estratégia (ex.: S2_AGR_1x3):
      - controle de reentrada por lado
      - posição aberta
      - PnL acumulado no dia
      - cooldown entre saídas e novas entradas
    """
    name: str
    tp_mult: int
    timeout_min: int
    real: bool = True

    last_open_ts_by_side: Dict[str, datetime] = field(default_factory=dict)
    open_trade: Optional[Dict[str, Any]] = None
    last_exit_ts: Optional[datetime] = None
    pnl_points_real: float = 0.0

    def can_open(self, ts_pivo: datetime, side: str) -> bool:
        """
        Verifica se pode abrir uma nova operação:
          - respeita cooldown após saída
          - bloqueio temporário de reentrada no mesmo lado
          - impede nova entrada se já há posição aberta
        """
        # cooldown após saída
        if self.last_exit_ts and ts_pivo <= self.last_exit_ts + timedelta(seconds=C.COOLDOWN_S):
            return False

        # bloqueio por lado
        k = f"{self.name}:{side}"
        last = self.last_open_ts_by_side.get(k)
        if last and (ts_pivo <= last + timedelta(seconds=C.REENTRY_BLOCK_S)):
            return False

        # não abre se já há uma posição viva
        return self.open_trade is None

    def mark_open(self, side: str, ts: datetime):
        """Marca a hora da última abertura por lado."""
        self.last_open_ts_by_side[f"{self.name}:{side}"] = ts

    def reset_day(self):
        """Reseta estado intradiário (ao virar o dia)."""
        self.last_open_ts_by_side.clear()
        self.open_trade = None
        self.last_exit_ts = None
        self.pnl_points_real = 0.0
