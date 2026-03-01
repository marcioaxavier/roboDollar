# -*- coding: utf-8 -*-
"""
loader.py — leitura ROBUSTA de DOLPRO_*.csv e DOLPRO_clean.csv (tab-separated)
Série agregada em 1s: Preco_last (last), Vol (sum), Delta (sum), tick (=Preco_last*2)

Aceita:
- DOLPRO_DD_MM_AAAA.csv (sem cabeçalho; colunas esperadas por TAB):
    Hora  Tipo  Preco  Quantidade  ...
- DOLPRO_clean.csv (com cabeçalho; colunas por TAB):
    Hora  Tipo  ...  Preco  Quantidade  ...

Regras:
- Ignora linhas "Trade".
- Para "Compra": Delta += Quantidade ; "Venda": Delta -= Quantidade
- Preco aceita vírgula ou ponto (e remove separadores de milhar usuais).
"""

from __future__ import annotations
import os, re
from datetime import date, datetime
from typing import List, Optional, Tuple
import pandas as pd

# pasta raiz (um nível acima de core/)
PASTA = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

RE_ARQ_DATA = re.compile(r"DOLPRO(?:_clean)?_(\d{2})_(\d{2})_(\d{4})\.csv$", re.IGNORECASE)

# ---------------------------------------------------------------------
# helpers de arquivo
# ---------------------------------------------------------------------
def arquivo_de_hoje(prefixo: str = "DOLPRO") -> str:
    """Escolhe o arquivo do dia. Tenta na ordem:
       DOLPRO_DD_MM_AAAA.csv, DOLPRO_clean_DD_MM_AAAA.csv, DOLPRO_clean.csv, DOLPRO.csv
    """
    today = date.today()
    dd, mm, yyyy = f"{today.day:02d}", f"{today.month:02d}", f"{today.year:04d}"
    candidatos = [
        f"{prefixo}_{dd}_{mm}_{yyyy}.csv",
        f"{prefixo}_clean_{dd}_{mm}_{yyyy}.csv",
        "DOLPRO_clean.csv",
        "DOLPRO.csv",
    ]
    for nome in candidatos:
        p = os.path.join(PASTA, nome)
        if os.path.exists(p):
            return p
    # fallback: o primeiro da lista (provável do dia) mesmo que não exista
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

def _read_all_lines(path: str, max_lines: Optional[int] = None) -> List[str]:
    """Leitura tolerante a encoding, retorna todas as linhas (ou cauda)."""
    for enc in ("utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="ignore") as f:
                ls = f.readlines()
            if max_lines and len(ls) > max_lines:
                return ls[-max_lines:]
            return ls
        except Exception:
            continue
    return []


# ---------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------
def _to_float_preco(raw: str) -> Optional[float]:
    s = (raw or "").strip()
    if not s:
        return None
    # normaliza: vírgula decimal -> ponto; remove pontos de milhar quando há vírgula
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None

def _parse_tabbed_line(fields: List[str]) -> Optional[Tuple[str, str, float, int, int]]:
    """
    fields: já splitados por '\t'; retornamos (Hora, Tipo, Preco, Vol, Delta) ou None.
    Esperamos ao menos: Hora, Tipo, Preco, Quantidade
    """
    if len(fields) < 4:
        return None

    hora = fields[0].strip()
    tipo = fields[1].strip().capitalize()
    preco_raw = fields[2].strip()
    qtd_raw = fields[3].strip()

    # ignora trades
    if tipo.lower() == "trade":
        return None

    # garante Compra/Venda
    if tipo not in ("Compra", "Venda"):
        return None

    preco = _to_float_preco(preco_raw)
    if preco is None:
        return None

    try:
        vol = int(qtd_raw)
    except Exception:
        # pode haver vazio em algumas linhas, trate como 0 (desprezamos)
        return None

    delta = vol if tipo == "Compra" else -vol
    return hora, tipo, float(preco), int(vol), int(delta)


def _parse_lines_tabbed(lines: List[str]) -> pd.DataFrame:
    rows: List[Tuple[str, str, float, int, int]] = []
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        # split por TAB
        parts = s.split("\t")
        parsed = _parse_tabbed_line(parts)
        if parsed:
            rows.append(parsed)

    if not rows:
        return pd.DataFrame(columns=["Hora", "Tipo", "Preco", "Vol", "Delta"])
    return pd.DataFrame(rows, columns=["Hora", "Tipo", "Preco", "Vol", "Delta"])


def carregar_ultimas(path: str, tail: int = 200_000) -> pd.DataFrame:
    """
    Lê as últimas 'tail' linhas do arquivo e retorna DataFrame com:
    Hora(str), Tipo(str), Preco(float), Vol(int), Delta(int)
    """
    lines = _read_all_lines(path, max_lines=tail)
    if not lines:
        return pd.DataFrame(columns=["Hora", "Tipo", "Preco", "Vol", "Delta"])

    # Se tiver cabeçalho "Hora\tTipo", pulamos a primeira linha
    if lines and lines[0].lower().startswith("hora\t"):
        lines = lines[1:]

    # Parse genérico por TAB
    return _parse_lines_tabbed(lines)


def clean_to_ts1s(df_raw: pd.DataFrame, path_or_today: Optional[str] = None) -> pd.DataFrame:
    """
    Agrega para 1s:
      Preco_last = last(Preco) no segundo
      Vol        = sum(Vol)
      Delta      = sum(Delta)
      tick       = round(Preco_last * 2)
    """
    if df_raw is None or df_raw.empty:
        return pd.DataFrame(columns=["ts", "Preco_last", "Vol", "Delta", "tick"])

    base_date = _infer_data_from_filename(path_or_today) if isinstance(path_or_today, str) else date.today()
    # monta timestamp completo
    try:
        ts = pd.to_datetime(
            df_raw["Hora"].apply(lambda h: f"{base_date.isoformat()} {str(h).strip()}"),
            format="%Y-%m-%d %H:%M:%S:%f",
            errors="coerce",
        )
    except Exception:
        ts = pd.to_datetime(
            df_raw["Hora"].apply(lambda h: f"{base_date.isoformat()} {str(h).strip()}"),
            errors="coerce",
        )

    df = df_raw.copy()
    df["ts"] = ts
    df = df.dropna(subset=["ts"])
    if df.empty:
        return pd.DataFrame(columns=["ts", "Preco_last", "Vol", "Delta", "tick"])

    df = df.set_index("ts").sort_index()

    # agrega em 1s
    agg = {"Preco": "last", "Vol": "sum", "Delta": "sum"}
    df1s = df.resample("1S").agg(agg).dropna(subset=["Preco"])
    if df1s.empty:
        return pd.DataFrame(columns=["ts", "Preco_last", "Vol", "Delta", "tick"])

    df1s = df1s.rename(columns={"Preco": "Preco_last"})
    df1s["tick"] = (df1s["Preco_last"] * 2.0).round().astype("int64")
    return df1s.reset_index()
