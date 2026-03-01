# -*- coding: utf-8 -*-
"""
ROBO_S2_AGR_replay_live.py — Estratégia do Replay S2_AGR_1x3 (TrendDay Breakout) rodando AO VIVO
com execução via fila do SuperDOM (F1/F4/F9) usando logs/exec_queue.csv.

Ajuste mínimo (2026-01-19):
- Compatibilidade com o layout real do DOLPRO_clean.csv:
  Hora;Tipo;Categoria;Preco;Preco_fmt;Quantidade;...;Agente
- Cálculo do lado (delta) por prioridade: Agente -> Categoria -> Tipo (Opção A)
- Normalização do retorno do _read_tail() quando vier sem header (colunas numéricas)
- Evita RAW rows = 0 por descarte indevido.
"""

import os, sys, re, time, csv, json, uuid, glob
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional, Tuple, List

import pandas as pd
import numpy as np

# ===================== Paths / Ambiente =====================
# import shared configuration with path constants
from config import PASTA, LOGS_DIR, REPORTS, PARAMS_FILE, QUEUE_FILE
from config import TAIL_BYTES_PRIMARY, TAIL_BYTES_FALLBACK, MIN_TAIL_SPAN_SEC

# alias used by legacy code
LOGS = LOGS_DIR

# ensure directories exist (config may not create them)
os.makedirs(LOGS_DIR, exist_ok=True)
os.makedirs(REPORTS, exist_ok=True)

FORCE_TAIL_ONLY = True          # <<< LIVE: não alterna para read_csv()
TAIL_RETRIES = 8                # <<< aumenta tolerância a lock/latência



# ===================== Config Geral =====================
TICK_SIZE = 0.5
POLL_SECONDS = 0.05   # leitura do arquivo e avaliação de sinais
POSITION_POLL_SECONDS = 0.02  # polling mais rápido quando há posição aberta (TP/SL)

# replay-like windows
WIN_D30_S   = 30
WIN_V5M_S   = 300
WIN_SLOPE_S = 60

# cap de “climax”
D30_CAP_FRAC = 2.20

# slope sign gate
SLOPE_SIGN_MIN = 0.00

# ===================== Exec via fila (ALINHADO com Superdom_exec.py) =====================
# O Superdom_exec.py mapeia:
#   BUY -> F1, SELL -> F4, FLATTEN -> F9
#
# Colunas mínimas esperadas:
#   timestamp;action;setup;motivo;prob;ev;status
# (o executor pode acrescentar 'key' ao regravar)
QUEUE_COLS = ["timestamp", "action", "setup", "motivo", "prob", "ev", "status"]

def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _dbg(msg: str):
    print(f"[DBG] {msg}")


def _safe_last(series, default=None):
    try:
        return series.iloc[-1] if series is not None and len(series) > 0 else default
    except Exception:
        return default

def _ensure_queue_header():
    if not os.path.exists(QUEUE_FILE):
        with open(QUEUE_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(QUEUE_COLS)

def _enqueue(action: str, setup: str, motivo: str, prob: float = 1.0, ev: str = "") -> str:
    """
    Enfileira 1 linha compatível com o Superdom_exec.py.
    status sempre começa como PENDING; o executor marca DONE/FAILED/STALE etc.
    """
    _ensure_queue_header()
    rid = str(uuid.uuid4())[:8]
    row = [_now_str(), action.upper(), setup, motivo, f"{float(prob):.4f}", str(ev), "PENDING"]

    with open(QUEUE_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(row)

    print(f"[QUEUE] {action.upper():7s} rid={rid} motivo={motivo} setup={setup}")
    return rid

# ===================== Diagnóstico: motivos de NÃO entrada =====================
# Loga motivo com throttling para não afetar performance (padrão: 3s por motivo).
NO_ENTRY_LOG = os.path.join(LOGS_DIR, "no_entry_log.csv")
_last_no_entry = {"reason": None, "t": 0.0}

def _log_no_entry(reason: str, *, ts=None, px=None, d30=None, v5m=None, slope60=None,
                  thr_d30=None, thr_v5m=None, thr_slope=None,
                  dom_score=None, dom_on=None, dominant=None, side_str=None):
    try:
        now = time.time()
        # throttle: só loga se mudou o motivo ou se passou 3s
        if reason == _last_no_entry["reason"] and (now - _last_no_entry["t"]) < 3.0:
            return
        _last_no_entry["reason"] = reason
        _last_no_entry["t"] = now

        sside = str(side_str or "")
        msg = (
            f"[NO_ENTRY] {reason} | side={sside} px={px} d30={d30} v5m={v5m} slope60={slope60} "
            f"| thr(d30={thr_d30},v5m={thr_v5m},slope={thr_slope}) "
            f"| dom_score={dom_score} dom_on={dom_on} dominant={dominant}"
        )
        print(msg)

        header = "ts,reason,side,px,d30,v5m,slope60,thr_d30,thr_v5m,thr_slope60,dom_score,dom_on,dominant\n"
        row = f"{ts},{reason},{sside},{px},{d30},{v5m},{slope60},{thr_d30},{thr_v5m},{thr_slope},{dom_score},{dom_on},{dominant}\n"

        if not os.path.exists(NO_ENTRY_LOG):
            with open(NO_ENTRY_LOG, "w", encoding="utf-8") as f:
                f.write(header)
                f.write(row)
        else:
            with open(NO_ENTRY_LOG, "a", encoding="utf-8") as f:
                f.write(row)
    except Exception:
        pass

# ===================== Leitura do CLEAN =====================
def _arquivo_clean() -> Optional[str]:
    """Return most recent clean or raw file, searching in base and ativos."""
    # check primary clean location
    p1 = os.path.join(PASTA, "DOLPRO_clean.csv")
    if os.path.exists(p1):
        return p1
    # look in historico
    cands = sorted(glob.glob(os.path.join(PASTA, "historico", "DOLPRO_clean_*.csv")))
    if cands:
        return cands[-1]
    # look for raw files first in PASTA then in ativos
    for base_dir in (PASTA, getattr(__import__('config'), 'ATIVOS_DIR', None)):
        if not base_dir:
            continue
        cands2 = sorted(glob.glob(os.path.join(base_dir, "DOLPRO_*.csv")))
        if cands2:
            return cands2[-1]
    return None

# ===== Header cache do DOLPRO_clean (para tail sem header) =====
_CLEAN_HEADER_CACHE: Dict[str, List[str]] = {}

def _get_clean_header(arq: str) -> Optional[List[str]]:
    try:
        if arq in _CLEAN_HEADER_CACHE:
            return _CLEAN_HEADER_CACHE[arq]
        with open(arq, "r", encoding="utf-8-sig", errors="ignore") as f:
            line = f.readline().strip()
        if not line or ";" not in line:
            return None
        hdr = [c.strip() for c in line.split(";") if c.strip() != ""]
        if not hdr:
            return None
        _CLEAN_HEADER_CACHE[arq] = hdr
        return hdr
    except Exception:
        return None


# ===== Tail reader local para DOLPRO_clean.csv (schema final: ts,price,qty,delta) =====
# Motivo: o módulo DOLPRO_clean.py pode NÃO expor _read_tail(); nesse caso, o robô precisa ler
# o clean diretamente sem cair em CLEAN_EMPTY.
_CLEAN_CSV_HEADER_LINE: Dict[str, str] = {}

def _get_clean_csv_header_line(arq: str) -> str:
    """Retorna a linha de header (com \n) para CSV vírgula. Cache por arquivo."""
    try:
        if arq in _CLEAN_CSV_HEADER_LINE:
            return _CLEAN_CSV_HEADER_LINE[arq]
        with open(arq, "r", encoding="utf-8-sig", errors="ignore") as f:
            line = f.readline().strip()
        # fallback seguro
        if not line or "," not in line:
            line = "ts,price,qty,delta"
        if line.lower().replace(" ", "") != "ts,price,qty,delta":
            # se vier diferente, ainda assim força o schema esperado
            line = "ts,price,qty,delta"
        out = line + "\n"
        _CLEAN_CSV_HEADER_LINE[arq] = out
        return out
    except Exception:
        return "ts,price,qty,delta\n"

def _read_tail_clean_csv(arq: str, tail_bytes: int) -> pd.DataFrame:
    """
    Lê o final de um CSV separado por vírgula de forma leve (por bytes).
    - Remove a primeira linha parcial do chunk
    - Prepend header 'ts,price,qty,delta'
    """
    try:
        size = os.path.getsize(arq)
        if size <= 0:
            return pd.DataFrame(columns=["ts","price","qty","delta"])
        start = max(0, size - int(tail_bytes))
        with open(arq, "rb") as f:
            f.seek(start)
            raw = f.read()
        try:
            s = raw.decode("utf-8-sig", errors="ignore")
        except Exception:
            s = raw.decode("latin-1", errors="ignore")

        # se começamos no meio de uma linha, descarta a primeira linha parcial
        lines = s.splitlines()
        if start > 0 and len(lines) > 0:
            lines = lines[1:]

        # filtra linhas plausíveis (4 campos com vírgula)
        good = []
        for ln in lines:
            ln = ln.strip()
            if not ln or ln.lower().startswith("ts,price"):
                continue
            if ln.count(",") < 3:
                continue
            good.append(ln)

        if not good:
            return pd.DataFrame(columns=["ts","price","qty","delta"])

        csv_text = _get_clean_csv_header_line(arq) + "\n".join(good) + "\n"
        from io import StringIO
        df = pd.read_csv(StringIO(csv_text), sep=",", engine="python", on_bad_lines="skip")
        # garante colunas esperadas
        exp = ["ts","price","qty","delta"]
        if list(df.columns) != exp:
            # força seletor por nome se possível
            df = df[[c for c in exp if c in df.columns]].copy() if any(c in df.columns for c in exp) else df
            for c in exp:
                if c not in df.columns:
                    df[c] = np.nan
            df = df[exp]
        return df
    except Exception:
        return pd.DataFrame(columns=["ts","price","qty","delta"])

def _ensure_clean_columns(df: pd.DataFrame, arq: Optional[str] = None) -> pd.DataFrame:
    """
    _read_tail() do DOLPRO_clean pode retornar df sem header (colunas numéricas)
    ou com separador errado (1 coluna só).
    Normaliza:
      - Se já estiver no schema final: ts,price,qty,delta -> retorna.
      - Se vier com 1 coluna 'ts,price,qty,delta' (sep errado) -> faz split.
      - Se vier sem header (colunas numéricas) -> tenta header real do arquivo.
      - Fallback: comportamento antigo (schema bruto do Profit).
    """
    try:
        if df is None or df.empty:
            return df

        cols = list(df.columns)

        # 0) Já está no schema final
        if set(["ts", "price", "qty", "delta"]).issubset(set(map(str, cols))):
            return df

        # 1) Separador errado: veio tudo numa coluna só (ex: 'ts,price,qty,delta' ou 'Hora;Tipo;...')
        if len(cols) == 1 and isinstance(cols[0], str):
            c0 = cols[0]
            if "," in c0 and all(k in c0 for k in ["ts", "price", "qty", "delta"]):
                hdr = [h.strip() for h in c0.split(",")]
                df2 = df[c0].astype(str).str.split(",", expand=True)
                if df2.shape[1] >= len(hdr):
                    df2 = df2.iloc[:, :len(hdr)]
                    df2.columns = hdr
                    return df2
            if ";" in c0 and all(k in c0 for k in ["Hora", "Tipo", "Preco", "Quantidade"]):
                hdr = [h.strip() for h in c0.split(";")]
                df2 = df[c0].astype(str).str.split(";", expand=True)
                if df2.shape[1] >= len(hdr):
                    df2 = df2.iloc[:, :len(hdr)]
                    df2.columns = hdr
                    return df2

        # 2) Sem header (colunas numéricas)
        is_numeric_header = bool(cols) and all(isinstance(c, int) for c in cols[: min(3, len(cols))])
        if is_numeric_header:
            hdr = _get_clean_header(arq) if arq else None
            if hdr and df.shape[1] >= len(hdr):
                df = df.iloc[:, :len(hdr)].copy()
                df.columns = hdr
                return df

            expected = [
                "Hora", "Tipo", "Categoria", "Preco", "Preco_fmt", "Quantidade",
                "Codigo_Agressao_raw", "Codigo_Corretora_raw", "Agente"
            ]
            if df.shape[1] >= len(expected):
                df = df.iloc[:, :len(expected)].copy()
                df.columns = expected

        return df
    except Exception:
        return df
def _to_dt_from_hora(h) -> Optional[datetime]:
    t = str(h).strip()
    # Aceita "13:47:22:158" e "13:47:22,158" e variantes com "." etc.
    m = re.search(r"(\d{2}:\d{2}:\d{2}(?:[:.,]\d+)?)", t)
    if not m:
        return None

    s = m.group(1)

    # Se vier "13:47:22:158", troca apenas o último ":" por "."
    if re.match(r"^\d{2}:\d{2}:\d{2}:\d+$", s):
        parts = s.split(":")
        s = f"{parts[0]}:{parts[1]}:{parts[2]}.{parts[3]}"

    s = s.replace(",", ".")
    for fmt in ("%H:%M:%S.%f", "%H:%M:%S"):
        try:
            dtm = datetime.strptime(s, fmt)
            return datetime.combine(datetime.now().date(), dtm.time())
        except Exception:
            pass
    return None


def _side_from_row(df: pd.DataFrame) -> np.ndarray:
    """
    Opção A (prioridade):
      1) Agente (Comprador/Vendedor)
      2) Categoria (COMPRADOR/VENDEDOR)
      3) Tipo (Compra/Venda)
    Retorna array com +1, -1, 0
    """
    n = len(df)
    side = np.zeros(n, dtype=int)

    def _map_series(s: pd.Series) -> np.ndarray:
        x = s.astype(str).str.lower()
        # compra
        buy = x.str.contains("compr")
        # venda
        sell = x.str.contains("vend")
        out = np.where(buy, 1, np.where(sell, -1, 0))
        return out

    # 1) Agente
    if "Agente" in df.columns:
        ag = df["Agente"].astype(str)
        mask = ag.str.strip().ne("") & ag.notna()
        if mask.any():
            tmp = _map_series(df.loc[mask, "Agente"])
            side[mask.to_numpy()] = tmp

    # 2) Categoria (onde side ainda 0)
    if "Categoria" in df.columns:
        mask = (side == 0)
        cat = df["Categoria"].astype(str)
        mask2 = mask & cat.str.strip().ne("") & cat.notna()
        if mask2.any():
            tmp = _map_series(df.loc[mask2, "Categoria"])
            side[mask2] = tmp

    # 3) Tipo (onde side ainda 0)
    if "Tipo" in df.columns:
        mask = (side == 0)
        tp = df["Tipo"].astype(str)
        mask2 = mask & tp.str.strip().ne("") & tp.notna()
        if mask2.any():
            tmp = _map_series(df.loc[mask2, "Tipo"])
            side[mask2] = tmp

    return side

def _carregar_chunk_clean(arq: str) -> pd.DataFrame:
    # tenta usar DOLPRO_clean._read_tail se existir
    try:
        if PASTA not in sys.path:
            sys.path.insert(0, PASTA)
        import importlib
        g = importlib.import_module("DOLPRO_clean")
    except Exception:
        g = None

    df = None
    if g is not None and hasattr(g, "_read_tail"):
        for k in range(int(TAIL_RETRIES)):
            try:
                # 1) tenta tail padrão
                df = g._read_tail(arq, TAIL_BYTES_PRIMARY)
                df = _ensure_clean_columns(df, arq)


                # 2) se span curto, tenta tail maior (mesmo método)
                try:
                    if df is not None and len(df) > 5 and "ts" in df.columns:
                        tmin = pd.to_datetime(df["ts"], errors="coerce").min()
                        tmax = pd.to_datetime(df["ts"], errors="coerce").max()
                        if pd.notna(tmin) and pd.notna(tmax):
                            span = (tmax - tmin).total_seconds()
                            if span < MIN_TAIL_SPAN_SEC:
                                df2 = g._read_tail(arq, TAIL_BYTES_FALLBACK)
                                df2 = _ensure_clean_columns(df2, arq)

                                if df2 is not None and len(df2) > len(df):
                                    df = df2
                except Exception:
                    pass

                # 3) se vier vazio, trata como falha e tenta de novo
                if df is None or len(df) == 0:
                    df = None
                    time.sleep(0.04 * (k + 1))
                    continue

                break

            except PermissionError:
                # arquivo sendo escrito: backoff curto
                time.sleep(0.04 * (k + 1))
            except Exception as e:
                _dbg(f"DOLPRO_clean._read_tail err: {e!r}")
                time.sleep(0.04 * (k + 1))

    
    # Se não existe _read_tail no módulo, mas o arquivo já é o schema final (ts,price,qty,delta),
    # usa tail local (por bytes) para manter performance e evitar CLEAN_EMPTY.
    if df is None:
        try:
            # detecta schema final pelo header do arquivo
            with open(arq, "r", encoding="utf-8-sig", errors="ignore") as f:
                h0 = f.readline().strip().lower().replace(" ", "")
            if h0.startswith("ts,price,qty,delta"):
                for k in range(int(TAIL_RETRIES)):
                    df = _read_tail_clean_csv(arq, TAIL_BYTES_PRIMARY)
                    if df is not None and len(df) > 0:
                        break
                    df = _read_tail_clean_csv(arq, TAIL_BYTES_FALLBACK)
                    if df is not None and len(df) > 0:
                        break
                    df = None
                    time.sleep(0.04 * (k + 1))
        except Exception:
            df = None

# Se tail falhou:
    if df is None:
        if FORCE_TAIL_ONLY:
            # LIVE estável: não alterna método (evita distorção de janelas)
            return pd.DataFrame(columns=["ts", "price", "qty", "delta"])
        else:
            # modo diagnóstico (opcional): permite fallback pesado
            try:
                df = pd.read_csv(arq, sep=",", engine="python", on_bad_lines="skip")
            except Exception as e:
                _dbg(f"csv read err: {e!r}")
                return pd.DataFrame(columns=["ts", "price", "qty", "delta"])


    # precisa ter Hora (ou ts) para seguir
    if "ts" not in df.columns:
        if "Hora" in df.columns:
            df["ts"] = df["Hora"].apply(_to_dt_from_hora)
        else:
            return pd.DataFrame(columns=["ts", "price", "qty", "delta"])

    df = df.dropna(subset=["ts"])


    # Caso o arquivo já esteja no schema FINAL (gerado pelo DOLPRO_clean.py): ts,price,qty,delta
    # NÃO recalcula delta pelo lado (Agente/Categoria/Tipo), senão zera o delta.
    if set(["ts", "price", "qty", "delta"]).issubset(set(df.columns)) and not any(c in df.columns for c in ["Agente","Categoria","Tipo","Hora","Preco","Quantidade"]):
        df["ts"] = pd.to_datetime(df["ts"], errors="coerce")
        df["price"] = pd.to_numeric(df["price"], errors="coerce")
        df["qty"] = pd.to_numeric(df["qty"], errors="coerce")
        df["delta"] = pd.to_numeric(df["delta"], errors="coerce")
        df = df.dropna(subset=["ts","price","qty","delta"])
        return df[["ts","price","qty","delta"]].sort_values("ts").reset_index(drop=True)

    # price
    if "Preco" in df.columns:
        df["price"] = pd.to_numeric(df["Preco"], errors="coerce")
    elif "price" not in df.columns:
        df["price"] = np.nan

    # qty
    if "Quantidade" in df.columns:
        df["qty"] = pd.to_numeric(df["Quantidade"], errors="coerce")
    elif "Qtd" in df.columns:
        df["qty"] = pd.to_numeric(df["Qtd"], errors="coerce")
    elif "qty" not in df.columns:
        df["qty"] = np.nan

    df = df.dropna(subset=["price", "qty"])

    # delta por lado (Opção A)
    side = _side_from_row(df)
    df["delta"] = df["qty"] * side

    # Não filtrar rigidamente por "Trade" — seu arquivo mistura Trade/Compra/Venda.
    # Mantemos linhas válidas por ts/price/qty; side=0 quando não detectável.

    return df[["ts", "price", "qty", "delta"]].sort_values("ts").reset_index(drop=True)

def _build_1s(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=["ts", "price", "vol", "delta"])
    g = df.groupby(pd.Grouper(key="ts", freq="1s"))
    out = g.agg(price=("price", "last"), vol=("qty", "sum"), delta=("delta", "sum")).dropna(subset=["price"]).reset_index()
    return out

def _add_features_1s(df1: pd.DataFrame) -> pd.DataFrame:
    df1 = df1.copy()
    df1["d30"] = df1["delta"].rolling(WIN_D30_S, min_periods=WIN_D30_S).sum()
    df1["v5m"] = df1["vol"].rolling(WIN_V5M_S, min_periods=WIN_V5M_S).sum()
    df1["slope60"] = df1["price"] - df1["price"].shift(WIN_SLOPE_S)
    df1["abs_d30"] = df1["d30"].abs()
    df1["abs_slope60"] = df1["slope60"].abs()
    return df1

# ===================== Params / Thresholds =====================
def _load_params_active() -> Dict[str, Any]:
    try:
        if os.path.exists(PARAMS_FILE):
            with open(PARAMS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        _dbg(f"params_active read err: {e!r}")
    return {}

def _get_thr(p: Dict[str, Any]) -> Dict[str, Any]:
    out = {
        "tp": 12.0,
        "sl": 4.5,
        "cooldown_sec": 60,
        "midday_filter": False,
        "midday_start": "11:30",
        "midday_end": "13:30",
        "midday_mult_d30": 1.00,
        "midday_mult_vol": 1.05,
        "midday_mult_slope": 1.05,

        "thr_d30": 300.0,
        "thr_v5m": 5000.0,
        "thr_slope60": 1.0,

        "dominant": "NEUTRAL",
        "dom_score": 0.0,
        "allow_countertrend": False,
        "only_with_dominant": True,

        "min_dom_score_breakout": 0.40,
        "dom_enter": None,
        "dom_hold": None,
        "dom_hyst": 0.10,

        # --- Trend bias / guards (reversíveis via params_active.json) ---
        "trend_bias": False,
        "trend_slope_thr": 0.12,
        "trend_dom_thr": 0.40,
        "counter_mult_d30": 1.15,
        "counter_mult_vol": 1.10,
        "counter_mult_slope": 1.10,
        "counter_dom_extra": 0.15,

        "zone_guard": False,
        "zone_step_pts": 5.0,
        "zone_max_hits": 3,
        "zone_window_min": 45,

        "stop_streak_guard": False,
        "stop_streak_max": 3,
        "streak_block_min": 20,
    }

    if isinstance(p.get("breakout"), dict):
        b = p["breakout"]
        out["thr_d30"] = float(b.get("thr_d30", out["thr_d30"]))
        out["thr_v5m"] = float(b.get("thr_vol5m", out["thr_v5m"]))
        out["thr_slope60"] = float(b.get("thr_slope60", out["thr_slope60"]))

    if isinstance(p.get("dominant"), dict):
        d = p["dominant"]
        out["dominant"] = str(d.get("dominant", out["dominant"])).upper()
        out["dom_score"] = float(d.get("dom_score", out["dom_score"]))
        out["min_dom_score_breakout"] = float(d.get("min_dom_score_breakout", out["min_dom_score_breakout"]))
        out["dom_enter"] = d.get("dom_enter", out["dom_enter"])
        out["dom_hold"] = d.get("dom_hold", out["dom_hold"])
        out["dom_hyst"] = float(d.get("dom_hyst", out["dom_hyst"]))

    for k in ["tp", "sl", "cooldown_sec", "midday_filter", "midday_start", "midday_end",
              "midday_mult_d30", "midday_mult_vol", "midday_mult_slope",
              "thr_d30", "thr_v5m", "thr_slope60",
              "dominant", "dom_score", "allow_countertrend", "only_with_dominant",
              "min_dom_score_breakout", "dom_enter", "dom_hold", "dom_hyst",
              "trend_bias", "trend_slope_thr", "trend_dom_thr", "counter_mult_d30", "counter_mult_vol", "counter_mult_slope", "counter_dom_extra",
              "zone_guard", "zone_step_pts", "zone_max_hits", "zone_window_min",
              "stop_streak_guard", "stop_streak_max", "streak_block_min"]:
        if k in p:
            try:
                if k in ["midday_filter", "allow_countertrend", "only_with_dominant", "trend_bias", "zone_guard", "stop_streak_guard"]:
                    out[k] = bool(p[k])
                elif k in ["midday_start", "midday_end", "dominant"]:
                    out[k] = str(p[k]).upper()
                else:
                    out[k] = float(p[k]) if k not in ["cooldown_sec"] else int(p[k])
            except Exception:
                pass

    if out["dom_enter"] is None:
        out["dom_enter"] = float(out["min_dom_score_breakout"])
    if out["dom_hold"] is None:
        out["dom_hold"] = max(0.0, float(out["dom_enter"]) - float(out["dom_hyst"]))
    if out["dom_hold"] > out["dom_enter"]:
        out["dom_hold"] = out["dom_enter"]

    return out

# ===================== Estado / Trade =====================
@dataclass
class OpenTrade:
    side: int
    entry_ts: datetime
    entry_px: float
    tp_pts: float
    sl_pts: float
    tp_px: float
    sl_px: float
    rid_entry: str
    last_action_ts: float

class DomHysteresis:
    def __init__(self):
        self.on = False

    def update(self, dom_score: float, dom_enter: float, dom_hold: float) -> bool:
        a = abs(float(dom_score))
        if not self.on:
            if a >= dom_enter:
                self.on = True
        else:
            if a < dom_hold:
                self.on = False
        return self.on


# ===================== Guards: estado (zona / streak) =====================
# Observação: tudo é reversível por params_active.json (trend_bias/zone_guard/stop_streak_guard).
_stop_zone_hits: Dict[tuple, list] = {}  # key: (side_str, zone_id) -> [time.time()...]
_stop_streak: Dict[str, int] = {"BUY": 0, "SELL": 0}
_block_until: Dict[str, float] = {"BUY": 0.0, "SELL": 0.0}

def _zone_id(px: float, step: float) -> float:
    try:
        return round(float(px) / float(step)) * float(step)
    except Exception:
        return float(px)

def _prune_hits(ts_list: list, now: float, window_sec: float) -> list:
    try:
        w = float(window_sec)
        return [t for t in ts_list if (now - float(t)) <= w]
    except Exception:
        return ts_list

def _in_midday(ts: datetime, start_hhmm: str, end_hhmm: str) -> bool:
    hhmm = ts.strftime("%H:%M")
    return (start_hhmm <= hhmm <= end_hhmm)

# ===================== MAIN LOOP =====================
def main():
    print("============================================================")
    print("ROBO_S2_AGR_replay_live — Live (fila SuperDOM) | build 2026-01-19")
    print("============================================================")

    arq = _arquivo_clean()
    if not arq or not os.path.exists(arq):
        print(f"[ERRO] Não encontrei arquivo clean para monitorar. Procurei DOLPRO_clean.csv em: {PASTA}")
        return

    print(f"[OK] Monitorando: {arq}")

    dom_h = DomHysteresis()
    open_trade: Optional[OpenTrade] = None
    # Track intrassegundo: último tick e extremos desde a entrada (para TP/SL mais rápido)
    last_seen_ts = None  # pode manter, mas não usar mais
    last_seen_n = 0      # NOVO: controla por número de linhas (não perde ticks com ts repetido)
    last_tick_px: Optional[float] = None
    pos_max_px: Optional[float] = None
    pos_min_px: Optional[float] = None
    last_entry_ts: Optional[datetime] = None

    MAX_1S_KEEP = WIN_V5M_S + WIN_SLOPE_S + 30

    while True:
        try:
            p = _load_params_active()
            thr = _get_thr(p)

            tp = float(thr["tp"])
            sl = float(thr["sl"])
            cooldown_sec = int(thr["cooldown_sec"])

            df = _carregar_chunk_clean(arq)

            print("[ARQ]", arq)
            print("[HDR]", list(df.columns)[:12])

            if df is not None and len(df) > 0:
                q = df["qty"].tail(500)
                d = df["delta"].tail(500)
                print(f"[SANITY] n={len(df)} qty_med={q.median():.2f} qty_max={q.max():.2f} delta_sum_30s≈{d.tail(2000).sum():.1f}")


            # Último tick do arquivo (preço do último negócio) e novos ticks desde a última iteração.
            # Isso permite detectar toques de TP/SL dentro do mesmo segundo (mais fiel ao Profit).
            new_df = df.iloc[0:0]
            if df is None or df.empty:
                _dbg("[NO_ENTRY] CLEAN_EMPTY | aguardando dados...")
                time.sleep(POLL_SECONDS)
                continue

            n = len(df)
            if n > 0:
                last_tick_px = float(_safe_last(df['price'], default=float('nan')))

                if last_seen_n == 0:
                    new_df = df.iloc[[-1]]
                elif n > last_seen_n:
                    new_df = df.iloc[last_seen_n:n]
                else:
                    new_df = df.iloc[0:0]

                last_seen_n = n

            # ===================== Saída (TP/SL) — HOT PATH =====================
            # Prioriza checar TP/SL com o menor custo possível (sem features), usando last_tick_px/new_df.
            if open_trade is not None and n > 0:
                side_str_ot = "BUY" if open_trade.side == 1 else "SELL"
                # garante extremos inicializados
                if pos_max_px is None or pos_min_px is None:
                    pos_max_px = open_trade.entry_px
                    pos_min_px = open_trade.entry_px

                # preço mais recente observado no arquivo
                px_probe = float(last_tick_px) if last_tick_px is not None else float(_safe_last(df["price"], default=float('nan')))

                # Atualiza extremos de forma monotônica (não depende do _tail "deslizar")
                try:
                    if new_df is not None and len(new_df) > 0 and "price" in new_df.columns:
                        pos_max_px = max(pos_max_px, float(new_df["price"].max()))
                        pos_min_px = min(pos_min_px, float(new_df["price"].min()))
                except Exception:
                    pass
                try:
                    pos_max_px = max(pos_max_px, float(px_probe))
                    pos_min_px = min(pos_min_px, float(px_probe))
                except Exception:
                    pass

                pnl_pts = (px_probe - open_trade.entry_px) * (1 if open_trade.side == 1 else -1)

                if open_trade.side == 1:  # BUY
                    tp_hit_ext = (pos_max_px >= open_trade.tp_px)
                    sl_hit_ext = (pos_min_px <= open_trade.sl_px)
                else:  # SELL
                    tp_hit_ext = (pos_min_px <= open_trade.tp_px)
                    sl_hit_ext = (pos_max_px >= open_trade.sl_px)

                tp_hit_pnl = (pnl_pts >= (open_trade.tp_pts - 0.25))  # meio-tick de tolerância
                sl_hit_pnl = (pnl_pts <= -(open_trade.sl_pts - 0.0))

                tp_hit = tp_hit_ext or tp_hit_pnl
                sl_hit = sl_hit_ext or sl_hit_pnl

                if tp_hit:
                    # guards: TP reseta streak do lado
                    if bool(thr.get("stop_streak_guard", False)):
                        try:
                            _stop_streak[side_str_ot] = 0
                        except Exception:
                            pass
                    _enqueue("FLATTEN", setup=f"S2_AGR|EXIT|TP|px={px_probe:.1f}|pnl={pnl_pts:.2f}", motivo="TP_hit")
                    open_trade = None
                    pos_max_px = None
                    pos_min_px = None
                    # timestamp de referência para cooldown
                    try:
                        last_entry_ts = pd.to_datetime(df["ts"].iloc[-1]).to_pydatetime()
                    except Exception:
                        last_entry_ts = datetime.now()
                    time.sleep(POSITION_POLL_SECONDS)
                    continue
                elif sl_hit:
                    # guards: registra SL para streak e zona
                    try:
                        now_wall = time.time()
                        # (1) streak
                        if bool(thr.get("stop_streak_guard", False)):
                            side_k = side_str_ot
                            other = "SELL" if side_k == "BUY" else "BUY"
                            _stop_streak[side_k] = int(_stop_streak.get(side_k, 0)) + 1
                            _stop_streak[other] = 0
                            max_streak = int(thr.get("stop_streak_max", 3))
                            if _stop_streak[side_k] >= max_streak:
                                block_sec = float(thr.get("streak_block_min", 20)) * 60.0
                                _block_until[side_k] = now_wall + block_sec
                                _dbg(f"[STREAK_BLOCK] side={side_k} streak={_stop_streak[side_k]} block_min={block_sec/60.0:.0f}")
                        # (2) zona
                        if bool(thr.get("zone_guard", False)):
                            zone_step = float(thr.get("zone_step_pts", 5.0))
                            zone_win_sec = float(thr.get("zone_window_min", 45)) * 60.0
                            zid = _zone_id(open_trade.entry_px, zone_step)
                            keyz = (side_str_ot, zid)
                            lst = _prune_hits(_stop_zone_hits.get(keyz, []), now_wall, zone_win_sec)
                            lst.append(now_wall)
                            _stop_zone_hits[keyz] = lst
                    except Exception:
                        pass
                    _enqueue("FLATTEN", setup=f"S2_AGR|EXIT|SL|px={px_probe:.1f}|pnl={pnl_pts:.2f}", motivo="SL_hit")
                    open_trade = None
                    pos_max_px = None
                    pos_min_px = None
                    try:
                        last_entry_ts = pd.to_datetime(df["ts"].iloc[-1]).to_pydatetime()
                    except Exception:
                        last_entry_ts = datetime.now()
                    time.sleep(POSITION_POLL_SECONDS)
                    continue

                # em posição, faz polling mais rápido para reduzir atraso de saída
                time.sleep(POSITION_POLL_SECONDS)
                continue

            # Só depois (sem posição) roda o pipeline de 1s/features
            df1 = _build_1s(df)
            if len(df1) > MAX_1S_KEEP:
                df1 = df1.iloc[-MAX_1S_KEEP:].reset_index(drop=True)

            df1f = _add_features_1s(df1)

            # warm-up: em live, pode não haver histórico suficiente ainda para gerar d30/v5m/slope60
            required_cols = ["d30", "v5m", "slope60"]
            if not all(c in df1f.columns for c in required_cols):
                _log_no_entry("WARMUP_MISSING_COLS")
                time.sleep(POLL_SECONDS)
                continue

            df1f = df1f.dropna(subset=required_cols).reset_index(drop=True)
            if df1f.empty:
                _log_no_entry("WARMUP_EMPTY_AFTER_DROPNA")
                time.sleep(POLL_SECONDS)
                continue

            last = df1f.iloc[-1]
            ts = pd.to_datetime(last["ts"]).to_pydatetime()
            px = float(last["price"])
            d30 = float(last["d30"])
            v5m = float(last["v5m"])
            slope60 = float(last["slope60"])


            # ===================== Saída (TP/SL) =====================
            if open_trade is not None:
                side_str_ot = "BUY" if open_trade.side == 1 else "SELL"
                # garante extremos inicializados
                if pos_max_px is None or pos_min_px is None:
                    pos_max_px = open_trade.entry_px
                    pos_min_px = open_trade.entry_px

                # Atualiza extremos para TP/SL de forma "monotônica" e independente do _tail deslizar:
                # - usa new_df (novos ticks desde a última iteração) quando disponível
                # - e SEMPRE considera px_probe (último negócio conhecido)
                px_probe = float(last_tick_px) if last_tick_px is not None else px

                try:
                    if new_df is not None and len(new_df) > 0 and "price" in new_df.columns:
                        pos_max_px = max(pos_max_px, float(new_df["price"].max()))
                        pos_min_px = min(pos_min_px, float(new_df["price"].min()))
                except Exception:
                    pass

                # fail-safe final: nunca deixa de atualizar com o último tick observado
                try:
                    pos_max_px = max(pos_max_px, float(px_probe))
                    pos_min_px = min(pos_min_px, float(px_probe))
                except Exception:
                    pass

                # FAIL-SAFE por PnL em pontos (se o extremo falhar, isso garante a saída)
                pnl_pts = (px_probe - open_trade.entry_px) * (1 if open_trade.side == 1 else -1)

                # Condições padrão por extremos
                if open_trade.side == 1:  # BUY
                    tp_hit_ext = (pos_max_px >= open_trade.tp_px)
                    sl_hit_ext = (pos_min_px <= open_trade.sl_px)
                else:  # SELL
                    tp_hit_ext = (pos_min_px <= open_trade.tp_px)
                    sl_hit_ext = (pos_max_px >= open_trade.sl_px)

                # Condições fail-safe por PnL (tolerância de 0.0 a 0.5 tick, ajuste se quiser)
                tp_hit_pnl = (pnl_pts >= (open_trade.tp_pts - 0.25))  # meio-tick de tolerância
                sl_hit_pnl = (pnl_pts <= -(open_trade.sl_pts - 0.0))

                tp_hit = tp_hit_ext or tp_hit_pnl
                sl_hit = sl_hit_ext or sl_hit_pnl

                if tp_hit:
                    # guards: TP reseta streak do lado
                    if bool(thr.get("stop_streak_guard", False)):
                        try:
                            _stop_streak[side_str_ot] = 0
                        except Exception:
                            pass
                    _enqueue("FLATTEN", setup=f"S2_AGR|EXIT|TP|px={px_probe:.1f}|pnl={pnl_pts:.2f}", motivo="TP_hit")
                    open_trade = None
                    pos_max_px = None
                    pos_min_px = None
                    last_entry_ts = ts   # <<< FIX: era entry_ts (bug)
                elif sl_hit:
                    # guards: registra SL para streak e zona
                    try:
                        now_wall = time.time()
                        # (1) streak
                        if bool(thr.get("stop_streak_guard", False)):
                            side_k = side_str_ot
                            other = "SELL" if side_k == "BUY" else "BUY"
                            _stop_streak[side_k] = int(_stop_streak.get(side_k, 0)) + 1
                            _stop_streak[other] = 0
                            max_streak = int(thr.get("stop_streak_max", 3))
                            if _stop_streak[side_k] >= max_streak:
                                block_sec = float(thr.get("streak_block_min", 20)) * 60.0
                                _block_until[side_k] = now_wall + block_sec
                                _dbg(f"[STREAK_BLOCK] side={side_k} streak={_stop_streak[side_k]} block_min={block_sec/60.0:.0f}")
                        # (2) zona
                        if bool(thr.get("zone_guard", False)):
                            zone_step = float(thr.get("zone_step_pts", 5.0))
                            zone_win_sec = float(thr.get("zone_window_min", 45)) * 60.0
                            zid = _zone_id(open_trade.entry_px, zone_step)
                            keyz = (side_str_ot, zid)
                            lst = _prune_hits(_stop_zone_hits.get(keyz, []), now_wall, zone_win_sec)
                            lst.append(now_wall)
                            _stop_zone_hits[keyz] = lst
                    except Exception:
                        pass
                    _enqueue("FLATTEN", setup=f"S2_AGR|EXIT|SL|px={px_probe:.1f}|pnl={pnl_pts:.2f}", motivo="SL_hit")
                    open_trade = None
                    pos_max_px = None
                    pos_min_px = None
                    last_entry_ts = ts

                time.sleep(POLL_SECONDS)
                continue

    

            # ===================== Cooldown =====================
            if last_entry_ts is not None:
                if (ts - last_entry_ts).total_seconds() < cooldown_sec:
                    _log_no_entry("COOLDOWN_ACTIVE", ts=ts, px=px)
                    time.sleep(POLL_SECONDS)
                    continue

            # ===================== Breakout (Replay) =====================
            thr_d30   = float(thr["thr_d30"])
            thr_v5m   = float(thr["thr_v5m"])
            thr_slope = float(thr["thr_slope60"])

            if bool(thr["midday_filter"]) and _in_midday(ts, str(thr["midday_start"]), str(thr["midday_end"])):
                thr_d30   *= float(thr["midday_mult_d30"])
                thr_v5m   *= float(thr["midday_mult_vol"])
                thr_slope *= float(thr["midday_mult_slope"])

            abs_d30 = abs(d30)
            abs_slope = abs(slope60)

            if (abs_d30 < thr_d30) or (v5m < thr_v5m) or (abs_slope < thr_slope):
                reason = "BREAKOUT_FAIL"
                if abs_d30 < thr_d30:
                    reason += "_D30"
                if v5m < thr_v5m:
                    reason += "_V5M"
                if abs_slope < thr_slope:
                    reason += "_SLOPE"
                _log_no_entry(reason, ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                              thr_d30=thr_d30, thr_v5m=thr_v5m, thr_slope=thr_slope)
                time.sleep(POLL_SECONDS)
                continue

            if abs_d30 > (D30_CAP_FRAC * thr_d30):
                _log_no_entry("CLIMAX_CAP", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60, thr_d30=thr_d30)
                time.sleep(POLL_SECONDS)
                continue

            # ===================== DOM fail-closed (histerese) =====================
            dom_score = float(thr["dom_score"])
            dom_enter = float(thr["dom_enter"])
            dom_hold  = float(thr["dom_hold"])
            dom_on = dom_h.update(dom_score, dom_enter, dom_hold)
            if not dom_on:
                _log_no_entry("DOM_FAIL_CLOSED", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                              dom_score=dom_score, dom_on=dom_on, dominant=thr.get("dominant"))
                time.sleep(POLL_SECONDS)
                continue

            sig_side = 1 if d30 >= 0 else -1
            side_str = "BUY" if sig_side == 1 else "SELL"

            # slope sign gate
            if (sig_side == 1 and slope60 <= SLOPE_SIGN_MIN) or (sig_side == -1 and slope60 >= -SLOPE_SIGN_MIN):
                _log_no_entry("SLOPE_SIGN_GATE", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                              dom_score=dom_score, dom_on=dom_on, dominant=thr.get("dominant"), side_str=side_str)
                time.sleep(POLL_SECONDS)
                continue

            # dominante gate
            dominant = str(thr["dominant"]).upper()
            only_with_dom = bool(thr["only_with_dominant"])
            allow_ct = bool(thr["allow_countertrend"])

            if dominant != "NEUTRAL" and only_with_dom and (not allow_ct):
                if (dominant == "UP" and sig_side < 0) or (dominant == "DOWN" and sig_side > 0):
                    _log_no_entry("DOMINANT_GATE", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                                  dom_score=dom_score, dom_on=dom_on, dominant=dominant, side_str=side_str)
                    time.sleep(POLL_SECONDS)
                    continue

            
            # ===================== Guards (trend bias / zona / streak) =====================
            # Nota: o lado do sinal é definido pelo setup (sig_side via d30). Aqui apenas ajustamos permissões.
            now_wall = time.time()

            # (A) Stop streak guard: bloqueia o lado que está errando repetidamente
            if bool(thr.get("stop_streak_guard", False)):
                side_key = side_str
                if now_wall < float(_block_until.get(side_key, 0.0)):
                    _log_no_entry("STREAK_BLOCK_ACTIVE", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                                  thr_d30=thr_d30, thr_v5m=thr_v5m, thr_slope=thr_slope,
                                  dom_score=dom_score, dom_on=dom_on, dominant=dominant, side_str=side_str)
                    time.sleep(POLL_SECONDS)
                    continue

            # (B) Zone guard: bloqueia insistência na mesma região (5 pts) após N stops
            if bool(thr.get("zone_guard", False)):
                zone_step = float(thr.get("zone_step_pts", 5.0))
                zone_hits_max = int(thr.get("zone_max_hits", 3))
                zone_win_sec = float(thr.get("zone_window_min", 45)) * 60.0
                cand_px = float(last_tick_px) if last_tick_px is not None else float(px)
                zid = _zone_id(cand_px, zone_step)
                keyz = (side_str, zid)
                hits = _prune_hits(_stop_zone_hits.get(keyz, []), now_wall, zone_win_sec)
                _stop_zone_hits[keyz] = hits
                if len(hits) >= zone_hits_max:
                    _dbg(f"[ZONE_BLOCK] side={side_str} zid={zid:.1f} hits={len(hits)}")
                    _log_no_entry("ZONE_BLOCK", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                                  thr_d30=thr_d30, thr_v5m=thr_v5m, thr_slope=thr_slope,
                                  dom_score=dom_score, dom_on=dom_on, dominant=dominant, side_str=side_str)
                    time.sleep(POLL_SECONDS)
                    continue

            # (C) Trend bias: em tendência forte (slope60 + dom_score), endurece contra-tendência
            if bool(thr.get("trend_bias", False)):
                t_slope = float(thr.get("trend_slope_thr", 0.12))
                t_dom   = float(thr.get("trend_dom_thr", 0.40))
                dom_extra = float(thr.get("counter_dom_extra", 0.15))

                trend = "NEUTRAL"
                # DOWN trend: slope negativo e dom_score negativo suficientemente fortes
                if (slope60 <= -t_slope) and (dom_score <= -t_dom):
                    trend = "DOWN"
                elif (slope60 >= +t_slope) and (dom_score >= +t_dom):
                    trend = "UP"

                # Contra tendência: exige confirmação MUITO mais forte (dom_score deve "virar" a favor do trade)
                if trend == "DOWN" and side_str == "BUY":
                    need = float(thr.get("dom_enter", 0.40)) + dom_extra
                    if dom_score < need:
                        _dbg(f"[TREND_BIAS] bloqueando BUY contra DOWN | slope60={slope60:.3f} dom={dom_score:.2f} need_dom>={need:.2f}")
                        _log_no_entry("TREND_BIAS_BLOCK_BUY", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                                      thr_d30=thr_d30, thr_v5m=thr_v5m, thr_slope=thr_slope,
                                      dom_score=dom_score, dom_on=dom_on, dominant=dominant, side_str=side_str)
                        time.sleep(POLL_SECONDS)
                        continue
                elif trend == "UP" and side_str == "SELL":
                    need = -(float(thr.get("dom_enter", 0.40)) + dom_extra)
                    if dom_score > need:
                        _dbg(f"[TREND_BIAS] bloqueando SELL contra UP | slope60={slope60:.3f} dom={dom_score:.2f} need_dom<={need:.2f}")
                        _log_no_entry("TREND_BIAS_BLOCK_SELL", ts=ts, px=px, d30=d30, v5m=v5m, slope60=slope60,
                                      thr_d30=thr_d30, thr_v5m=thr_v5m, thr_slope=thr_slope,
                                      dom_score=dom_score, dom_on=dom_on, dominant=dominant, side_str=side_str)
                        time.sleep(POLL_SECONDS)
                        continue
# ===================== ENTRADA =====================
            entry_px = last_tick_px if last_tick_px is not None else px
            if sig_side == 1:
                tp_px = entry_px + tp
                sl_px = entry_px - sl
            else:
                tp_px = entry_px - tp
                sl_px = entry_px + sl

            setup = (
                f"S2_AGR|{side_str}|px={entry_px:.1f}|tp={tp:.2f}|sl={sl:.2f}"
                f"|d30={d30:.1f}|v5m={v5m:.0f}|slope60={slope60:.2f}|dom={dominant}|doms={dom_score:.3f}"
            )

            rid = _enqueue("BUY" if sig_side == 1 else "SELL", setup=setup, motivo="breakout_replay_live")

            entry_ts = df["ts"].iloc[-1] if (df is not None and len(df) > 0) else ts

            open_trade = OpenTrade(
                side=sig_side,
                entry_ts=entry_ts,
                entry_px=entry_px,
                tp_pts=tp,
                sl_pts=sl,
                tp_px=tp_px,
                sl_px=sl_px,
                rid_entry=rid,
                last_action_ts=time.time()
            )

            pos_max_px = open_trade.entry_px
            pos_min_px = open_trade.entry_px
            last_entry_ts = ts

            time.sleep(POLL_SECONDS)

        except KeyboardInterrupt:
            print("\n[STOP] Interrompido pelo usuário.")
            break
        except Exception as e:
            _dbg(f"loop err: {e!r}")
            time.sleep(0.25)

if __name__ == "__main__":
    main()
