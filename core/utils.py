# -*- coding: utf-8 -*-
"""
utils.py — funções auxiliares do Robô Pivôs
"""

import os, csv, time, random, hashlib
from datetime import datetime
import pandas as pd

# ---------------------------------------
# Conversões básicas
# ---------------------------------------

def ticks_to_points(ticks: int) -> float:
    """Converte ticks em pontos (Mini Dólar = 0.5 ponto por tick)."""
    return float(ticks) * 0.5

def points_to_ticks(points: float) -> int:
    """Converte pontos em ticks (Mini Dólar = 0.5 ponto por tick)."""
    return int(round(points / 0.5))

def sha256_file(path: str) -> str:
    """Calcula SHA256 de um arquivo (útil para debug/consistência)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()

# ---------------------------------------
# CSV Resiliente (Windows lock-safe)
# ---------------------------------------

def append_csv_resilient(path: str, row: list[str], retries: int = 5, delay: float = 0.2):
    """
    Escreve uma linha no CSV mesmo se o Windows estiver bloqueando o arquivo (excel, antivírus etc).
    Tenta várias vezes antes de desistir.
    """
    for i in range(retries):
        try:
            with open(path, "a", newline="", encoding="utf-8") as f:
                csv.writer(f, delimiter=";").writerow(row)
            return True
        except PermissionError:
            if i == retries - 1:
                raise
            time.sleep(delay * (1 + random.random()))
    return False

def write_csv_header_if_missing(path: str, header: list[str]):
    """Cria o arquivo CSV com cabeçalho se ele não existir."""
    if not os.path.exists(path):
        with open(path, "w", newline="", encoding="utf-8") as f:
            csv.writer(f, delimiter=";").writerow(header)

# ---------------------------------------
# Datas / Horários
# ---------------------------------------

def agora_str() -> str:
    """Retorna horário atual em formato HH:MM:SS."""
    return datetime.now().strftime("%H:%M:%S")

def hoje_str() -> str:
    """Retorna data atual em formato YYYY-MM-DD."""
    return datetime.now().strftime("%Y-%m-%d")

def timestamp_str() -> str:
    """Retorna data+hora completa para logs (YYYY-MM-DD HH:MM:SS)."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# ---------------------------------------
# Pandas helpers
# ---------------------------------------

def safe_read_csv(path: str, sep=";", encoding="utf-8") -> pd.DataFrame:
    """Leitura segura de CSV, retorna DF vazio se não existir."""
    if not os.path.exists(path):
        return pd.DataFrame()
    try:
        return pd.read_csv(path, sep=sep, encoding=encoding)
    except Exception as e:
        print(f"[ERRO] Falha ao ler {path}: {e}")
        return pd.DataFrame()
