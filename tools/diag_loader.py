# -*- coding: utf-8 -*-
"""
loader.py — leitura robusta do DOLPRO_*.csv e montagem de série 1s

Formatos aceitos (linhas de cotações):
  A) "HH:MM:SS:ms;Compra|Venda;PRECO  VOL;DELTA"        (com espaço antes de VOL)
  B) "HH:MM:SS:ms;Compra|Venda;PRECO;VOL;DELTA"         (sem espaço)
  - PRECO pode ter ponto ou vírgula (ex.: 5372.5 ou 5.372,5)
Linhas "Trade" são ignoradas.
"""

from __future__ import annotations
import os, re
from datetime import date, datetime
from typing import List, Tuple, Optional
import pandas as pd

PASTA = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

RE_ARQ_DATA = re.compile(r"DOLPRO(?:_clean)?_(\d{2})_(\d{2})_(\d{4})\.csv$", re.IGNORECASE)

# Padrão A: com espaço entre "preco" e "vol;delta"
RE_TICK_SPACE = re.compile(
    r"""^(?P<h>\d{2}):(?P<m>\d{2}):(?P<s>\d{2}):(?P<ms>\d{3});
        (?P<tipo>Compra|Venda);
        (?P<preco>[0-9\.\,]+)\s+
        (?P<vol>\d+);(?P<delta>-?\d+)\s*$""",
    re.IGNORECASE | re.VERBOSE
)

# Padrão B: sem espaço — tudo separado por ';'
RE_TICK_SEMI = re.compile(
    r"""^(?P<h>\d{2}):(?P<m>\d{2}):(?P<s>\d{2}):(?P<ms>\d{3});
        (?P<tipo>Compra|Venda);
        (?P<preco>[0-9\.\,]+);
        (?P<vol>\d+);(?P<delta>-?\d+)\s*$""",
    re.IGNORECASE | re.VERBOSE
)

# Linha de trade (ignorar)
RE_TRADE = re.compile(r"^\d{2}:\d{2}:\d{2}:\d{3};Trade;.*$", re.IGNORECASE)


def arquivo_de_hoje(prefixo: str = "DOLPRO") -> str:
    today = date.today()
    dd, mm, yyyy = f"{today.day:02d}", f"{today.month:02d}", f"{today.year:04d}"
    candidatos = [
        f"{prefixo}_{dd}_{mm}_{yyyy}.csv",
        f"{prefixo}_clean_{dd}_{mm}_{yyyy}.csv",
    ]
    for nome in candidatos:
        p = os.path.join(PASTA, nome)
        if os.path.exists(p):
            return p
    return os.path.join(PASTA, candidatos[0])


def _infer_data_from_filename(path: str) -> date:
    m = RE_ARQ_DATA.search(os.path.basename(path))
    if m:
        dd, mm, yyyy = m.groups()
        try:
            return date(int(yyyy), int(mm), int(dd))
        except Exception:
            pass
    return date.today()


def _read_tail_lines(path: str, max_lines: int = 100_000) -> List[str]:
    # Leitura simples (rápida) e tolerante a encoding
    for enc in ("utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="ignore") as f:
                lines = f.readlines()
            return lines[-max_lines:] if max_lines and len(lines) > max_lines else lines
        except Exception:
            continue
    return []


def _to_float_preco(raw: str) -> Optional[float]:
    s = raw.strip()
    # normaliza vírgula como decimal; remove separadores de milhar comuns
    # exemplos: "5.372,5" -> "5372.5" ; "5372.5" -> "5372.5"
    if "," in s and "." in s:
        # Heurística: se a parte final for ,d, trate vírgula como decimal e remova pontos
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None


def _parse_one_line(ln: str):
    """Retorna tupla (hora, tipo, preco(float), vol(int), delta(int)) ou None se não casar."""
    ln = ln.strip()
    if not ln or RE_TRADE.match(ln):
        return None

    m = RE_TICK_SPACE.match(ln) or RE_TICK_SEMI.match(ln)
    if not m:
        return None

    h, mnt, s, ms = m.group("h", "m", "s", "ms")
    tipo = m.group("tipo").capitalize()
    preco = _to_float_preco(m.group("preco"))
    if preco is None:
        return None
    try:
        vol = int(m.group("vol"))
        delta = int(m.group("delta"))
    except Exception:
        return None
    hora = f"{h}:{mnt}:{s}:{ms}"
    return hora, tipo, float(preco), int(vol), int(delta)


def _parse_lines_to_df(lines: List[str]) -> pd.DataFrame:
    rows: List[Tuple[str, str, float, int, int]] = []
    for ln in lines:
        parsed = _parse_one_line(ln)
        if parsed:
            rows.append(parsed)
    if not rows:
        return pd.DataFrame(columns=["Hora", "Tipo", "Preco", "Vol", "Delta"])
    return pd.DataFrame(rows, columns=["Hora", "Tipo", "Preco", "Vol", "Delta"])


def carregar_ultimas(path: str, tail: int = 200_000) -> pd.DataFrame:
    lines = _read_tail_lines(path, max_lines=tail)
    return _parse_lines_to_df(lines)


def clean_to_ts1s(df_raw: pd.DataFrame, path_or_today: Optional[str] = None) -> pd.DataFrame:
    if df_raw is None or df_raw.empty:
        return pd.DataFrame(columns=["ts", "Preco_last", "Vol", "Delta", "tick"])

    base_date = _infer_data_from_filename(path_or_today) if isinstance(path_or_today, str) else date.today()

    try:
        ts = pd.to_datetime(
            df_raw["Hora"].apply(lambda h: f"{base_date.isoformat()} {h}"),
            format="%Y-%m-%d %H:%M:%S:%f",
            errors="coerce",
        )
    except Exception:
        ts = pd.to_datetime(
            df_raw["Hora"].apply(lambda h: f"{base_date.isoformat()} {h}"),
            errors="coerce",
        )

    df = df_raw.copy()
    df["ts"] = ts
    df = df.dropna(subset=["ts"])
    if df.empty:
        return pd.DataFrame(columns=["ts", "Preco_last", "Vol", "Delta", "tick"])

    df = df.set_index("ts").sort_index()
    agg = {"Preco": "last", "Vol": "sum", "Delta": "sum"}
    df1s = df.resample("1S").agg(agg).dropna(subset=["Preco"])
    if df1s.empty:
        return pd.DataFrame(columns=["ts", "Preco_last", "Vol", "Delta", "tick"])

    df1s = df1s.rename(columns={"Preco": "Preco_last"})
    df1s["tick"] = (df1s["Preco_last"] * 2.0).round().astype("int64")
    return df1s.reset_index()
