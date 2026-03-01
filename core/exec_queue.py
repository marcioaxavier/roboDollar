# -*- coding: utf-8 -*-
"""
exec_queue.py — fila de execução para o SuperDOM (BUY/SELL/FLATTEN)
"""

from __future__ import annotations
import os, uuid, csv
from datetime import datetime
from typing import List, Dict

from . import constants as C
from .utils import write_csv_header_if_missing

_QUEUE_HEADER = ["timestamp","action","setup","motivo","prob","ev","status"]

def ensure_queue_file():
    """Garante que o CSV da fila exista com cabeçalho."""
    os.makedirs(os.path.dirname(C.QUEUE_FILE), exist_ok=True)
    write_csv_header_if_missing(C.QUEUE_FILE, _QUEUE_HEADER)

def enqueue_exec(action: str, setup: str, motivo: str = "-", prob: float = 1.0, ev: float = 0.0) -> str:
    """
    Enfileira uma ação para o executor externo.
    action: BUY | SELL | FLATTEN
    Retorna um RID (id curto) do registro enfileirado.
    """
    ensure_queue_file()

    action = str(action or "").upper().strip()
    if action not in ("BUY","SELL","FLATTEN"):
        raise ValueError(f"Ação inválida para fila: {action}")

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rid = uuid.uuid4().hex[:10].upper()
    setup_tag = f"{setup}|RID={rid}"

    row = [ts, action, setup_tag, motivo, float(prob), float(ev), "PENDING"]

    # grava de forma simples; se o arquivo estiver bloqueado, o raise ajuda a diagnosticar
    with open(C.QUEUE_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(row)

    return rid

def read_pending(limit: int = 50) -> List[Dict]:
    """
    Leitura utilitária: retorna as últimas linhas (não filtra status).
    Só para debug/inspeção rápida.
    """
    if not os.path.exists(C.QUEUE_FILE):
        return []
    out: List[Dict] = []
    try:
        with open(C.QUEUE_FILE, "r", newline="", encoding="utf-8") as f:
            r = csv.DictReader(f, delimiter=";")
            rows = list(r)
            if not rows:
                return []
            for rec in rows[-limit:]:
                out.append(dict(rec))
    except Exception as e:
        print(f"[QUEUE] Falha ao ler fila: {e!r}")
    return out
