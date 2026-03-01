# -*- coding: utf-8 -*-
"""
DOLPRO_clean.py — Gerador em tempo real do DOLPRO_clean.csv (schema final: ts,price,qty,delta)

Modo B (mais robusto para LIVE):
- Cursor por linha no arquivo bruto DOLPRO_DD_MM_AAAA.csv (não depende de watermark por timestamp)
- Dedupe + sort por ts (resiste a linhas fora de ordem no bruto)
- Saída SEMPRE no schema final: ts,price,qty,delta (CSV com vírgula)
- Escrita atômica: .tmp -> os.replace (evita leituras "meio gravadas" pelo robô)

Compatível com arquivos brutos do Profit/RTD com colunas tipo:
Hora;Tipo;Categoria;Preco;Preco_fmt;Quantidade;Codigo_Agressao_raw;Codigo_Corretora_raw;Agente
ou variações sem header / com TAB.

Autor: patch mínimo orientado a estabilidade para ROBO_S2_AGR_replay_live
"""

from __future__ import annotations

import os
import re
import sys
import time
import json
import glob
import math
import shutil
from datetime import datetime, date
from dataclasses import dataclass
from typing import Optional, Tuple, List, Dict

import pandas as pd

# =========================
# Config (ajuste se quiser)
# =========================

# centralize path settings in a shared config module
from config import PASTA_ROOT, PASTA_HIST, OUT_CLEAN, STATE_FILE

POLL_SEC = 1.0
OUT_MAX_ROWS = 300_000          # poda do clean (mantém só o mais recente)
OUT_KEEP_DAYS_ON_SWITCH = False # se False: ao trocar de dia, zera o clean (recomendado)

DEBUG = True

# =========================
# Util
# =========================

def _dbg(msg: str) -> None:
    if DEBUG:
        print(f"[DBG] {msg}")

def _ensure_dir(p: str) -> None:
    os.makedirs(p, exist_ok=True)

def _atomic_write_csv(df: pd.DataFrame, out_path: str) -> None:
    tmp = out_path + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, out_path)

def _date_from_filename(path: str) -> Optional[date]:
    """Extrai DD_MM_AAAA do nome DOLPRO_19_02_2026.csv."""
    b = os.path.basename(path)
    m = re.search(r"DOLPRO_(\d{2})_(\d{2})_(\d{4})", b)
    if not m:
        return None
    dd, mm, yyyy = map(int, m.groups())
    try:
        return date(yyyy, mm, dd)
    except Exception:
        return None

def _find_latest_raw(root: str) -> Optional[str]:
    """Procura o bruto na pasta ROOT (e ativos) ignorando histórico."""
    dirs = [root]
    try:
        from config import ATIVOS_DIR
        if ATIVOS_DIR and ATIVOS_DIR not in dirs:
            dirs.append(ATIVOS_DIR)
    except Exception:
        pass
    pats = []
    for d in dirs:
        pats.extend([
            os.path.join(d, "DOLPRO_??_??_????.csv"),
            os.path.join(d, "DOLPRO_??_??_????_*.csv"),
        ])
    files: List[str] = []
    for pat in pats:
        files.extend(glob.glob(pat))
    files = [f for f in files if os.path.isfile(f) and "clean" not in os.path.basename(f).lower()]
    if not files:
        return None
    files.sort(key=lambda p: os.path.getmtime(p))
    return files[-1]

def _detect_delim(line: str) -> str:
    # prioridade: ';' depois ',' depois TAB
    if ";" in line:
        return ";"
    if "," in line:
        return ","
    if "\t" in line:
        return "\t"
    return ";"  # fallback

def _safe_float(s: str) -> Optional[float]:
    if s is None:
        return None
    s = str(s).strip()
    if not s or s.lower() == "nan":
        return None
    # aceita "5.199,00" ou "5199,5" ou "5199.5"
    s = s.replace(".", "").replace(",", ".") if ("," in s and s.count(",") == 1 and "." in s) else s.replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None

def _safe_int(s: str) -> Optional[int]:
    if s is None:
        return None
    s = str(s).strip()
    if not s or s.lower() == "nan":
        return None
    try:
        return int(float(s.replace(",", ".")))
    except Exception:
        return None

def _parse_hora_to_dt(base: date, hora: str) -> Optional[datetime]:
    """
    Hora no formato 'HH:MM:SS:ms' (ms 3 dígitos) ou 'HH:MM:SS.ms'.
    """
    h = str(hora).strip()
    if not h:
        return None
    # normaliza separador de ms
    if h.count(":") >= 3:
        parts = h.split(":")
        hh, mm, ss = parts[0], parts[1], parts[2]
        ms = parts[3]
        try:
            return datetime(
                base.year, base.month, base.day,
                int(hh), int(mm), int(ss),
                int(ms) * 1000
            )
        except Exception:
            return None
    if "." in h:
        try:
            dt0 = datetime.strptime(f"{base.isoformat()} {h}", "%Y-%m-%d %H:%M:%S.%f")
            return dt0
        except Exception:
            return None
    try:
        dt0 = datetime.strptime(f"{base.isoformat()} {h}", "%Y-%m-%d %H:%M:%S")
        return dt0
    except Exception:
        return None

def _row_to_trade(base: date, fields: List[str], delim: str) -> Optional[Tuple[str, float, int, int]]:
    """
    Converte uma linha do bruto em (ts, price, qty, delta).
    Suporta:
    - Com header: Hora;Tipo;Categoria;Preco;Preco_fmt;Quantidade;...;Agente
    - Sem header (variações): Hora;Tipo;Preco;Quantidade;...;Agente
    - Copiado do Excel (TAB)
    """
    # remove campos vazios no fim, mas preserva posição inicial
    f = [x.strip() for x in fields]
    if not f or len(f) < 4:
        return None

    # ignora header
    if "Hora" in f[0] and "Tipo" in (f[1] if len(f) > 1 else ""):
        return None
    if f[0].lower().startswith("hora") and "tipo" in (f[1].lower() if len(f) > 1 else ""):
        return None
    if f[0].lower().startswith("ts") and "price" in (f[1].lower() if len(f) > 1 else ""):
        return None

    hora = f[0]
    tipo = f[1] if len(f) > 1 else ""
    categoria = f[2] if len(f) > 2 else ""

    # heurística de colunas
    # caso com header completo: Preco em idx 3, Quantidade em idx 5, Agente último
    price = None
    qty = None
    agente = None

    if len(f) >= 6 and _safe_float(f[3]) is not None and _safe_int(f[5]) is not None:
        price = _safe_float(f[3])
        qty = _safe_int(f[5])
        agente = f[-1] if len(f) >= 1 else None
    else:
        # formato mais curto: Hora Tipo Preco Quantidade ... Agente
        # tenta achar first float após tipo/categoria
        cand = [_safe_float(x) for x in f[2:6]]
        idx_price = None
        for j,cv in enumerate(cand):
            if cv is not None:
                idx_price = 2 + j
                break
        if idx_price is None:
            return None
        price = _safe_float(f[idx_price])
        # qty: primeiro int após price
        idx_qty = None
        for k in range(idx_price + 1, min(len(f), idx_price + 4)):
            if _safe_int(f[k]) is not None:
                idx_qty = k
                break
        if idx_qty is None:
            return None
        qty = _safe_int(f[idx_qty])
        agente = f[-1] if len(f) >= 1 else None

    if price is None or qty is None:
        return None

    dt_ts = _parse_hora_to_dt(base, hora)
    if dt_ts is None:
        return None

    # lado (delta): prioridade agente -> categoria -> tipo
    s_ag = (agente or "").strip().lower()
    s_cat = (categoria or "").strip().lower()
    s_tipo = (tipo or "").strip().lower()

    side = None  # +1 comprador, -1 vendedor
    if "compr" in s_ag:
        side = +1
    elif "vend" in s_ag:
        side = -1
    elif "compr" in s_cat or "compr" in s_tipo:
        side = +1
    elif "vend" in s_cat or "vend" in s_tipo:
        side = -1
    else:
        # se não achar lado, ignora (não dá pra delta)
        return None

    delta = int(qty * side)
    return (dt_ts.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3], float(price), int(qty), int(delta))

def _load_state() -> Dict[str, object]:
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        return {}
    return {}

def _save_state(st: Dict[str, object]) -> None:
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception as e:
        _dbg(f"state save err: {e!r}")

def _read_new_lines(path: str, start_line: int) -> Tuple[int, List[str]]:
    """
    Retorna (new_cursor, lines[start_line:]).
    Leitura por linha para evitar problemas com timestamp fora de ordem.
    """
    # encoding: tenta utf-8-sig, senão latin-1
    try:
        with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
            all_lines = f.read().splitlines()
    except Exception:
        with open(path, "r", encoding="latin-1", errors="ignore") as f:
            all_lines = f.read().splitlines()

    if start_line < 0:
        start_line = 0
    if start_line > len(all_lines):
        start_line = len(all_lines)

    return len(all_lines), all_lines[start_line:]

def _backup_clean_if_any() -> None:
    if not os.path.exists(OUT_CLEAN):
        return
    _ensure_dir(PASTA_HIST)
    ts = datetime.now().strftime("%d_%m_%Y_%H%M%S")
    dst = os.path.join(PASTA_HIST, f"DOLPRO_clean_{ts}.csv")
    try:
        shutil.copy2(OUT_CLEAN, dst)
        print(f"[OK] Backup do clean -> {dst}")
    except Exception as e:
        _dbg(f"backup err: {e!r}")

def _load_existing_clean() -> pd.DataFrame:
    if not os.path.exists(OUT_CLEAN):
        return pd.DataFrame(columns=["ts", "price", "qty", "delta"])
    try:
        df = pd.read_csv(OUT_CLEAN)
        if list(df.columns) != ["ts", "price", "qty", "delta"]:
            # arquivo legado/ruim: ignora
            return pd.DataFrame(columns=["ts", "price", "qty", "delta"])
        return df
    except Exception:
        return pd.DataFrame(columns=["ts", "price", "qty", "delta"])

def _dedupe_sort_prune(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    # ts pode vir string; converte pra datetime para ordenação estável
    d = df.copy()
    d["ts_dt"] = pd.to_datetime(d["ts"], errors="coerce")
    d = d.dropna(subset=["ts_dt", "price", "qty", "delta"])
    # sanity: descarta preços absurdos (evita linhas quebradas/shift de colunas)
    d = d[(d["price"] > 1000.0) & (d["price"] < 100000.0)]
    # dedupe: exato em ts+price+qty+delta
    d = d.drop_duplicates(subset=["ts", "price", "qty", "delta"], keep="last")
    d = d.sort_values("ts_dt", kind="mergesort")  # estável
    if len(d) > OUT_MAX_ROWS:
        d = d.iloc[-OUT_MAX_ROWS:].copy()
    d = d.drop(columns=["ts_dt"])
    return d

def main() -> None:
    print("📡 Modo tempo real — pasta:", PASTA_ROOT)
    print("Saída (schema final):", OUT_CLEAN)
    print("Modo: B (cursor por linha) + dedupe + sort | Escrita atômica (.tmp -> os.replace)")
    print("")
    print("Arquivo monitorado | mtime | linhas | volume | último preço | horário último negócio")
    print("-" * 95)

    st = _load_state()
    last_raw = st.get("raw_file")
    cursor = int(st.get("cursor", 0) or 0)

    df_out = _load_existing_clean()

    while True:
        raw = _find_latest_raw(PASTA_ROOT)
        if not raw:
            time.sleep(POLL_SEC)
            continue

        if raw != last_raw:
            print(f"\n↪️ Trocando arquivo monitorado → {os.path.basename(raw)}")
            # novo dia/novo arquivo: backup e (opcional) zera
            if not OUT_KEEP_DAYS_ON_SWITCH:
                _backup_clean_if_any()
                df_out = pd.DataFrame(columns=["ts", "price", "qty", "delta"])
            cursor = 0
            last_raw = raw

        base = _date_from_filename(raw) or date.today()

        # lê novas linhas
        new_cursor, new_lines = _read_new_lines(raw, cursor)
        if new_cursor < cursor:
            # arquivo truncado (raro): reset
            _dbg("raw truncado (cursor > total). reset cursor=0")
            cursor = 0
            new_cursor, new_lines = _read_new_lines(raw, cursor)

        mtime = os.path.getmtime(raw)

        rows: List[Tuple[str, float, int, int]] = []
        for ln in new_lines:
            ln = ln.strip()
            if not ln:
                continue
            delim = _detect_delim(ln)
            fields = ln.split(delim)
            t = _row_to_trade(base, fields, delim)
            if t is not None:
                rows.append(t)

        if rows:
            df_new = pd.DataFrame(rows, columns=["ts", "price", "qty", "delta"])
            if df_out.empty:
                df_out = df_new.copy()
            else:
                df_out = pd.concat([df_out, df_new], ignore_index=True)
            df_out = _dedupe_sort_prune(df_out)
            try:
                _atomic_write_csv(df_out, OUT_CLEAN)
            except Exception as e:
                print(f"⚠️ Falha ao escrever CLEAN: {e!r}")

            cursor = new_cursor
            st = {"raw_file": last_raw, "cursor": cursor}
            _save_state(st)
        else:
            # mesmo sem rows válidos, atualiza cursor para não reler indefinidamente header/ruído
            cursor = new_cursor
            st = {"raw_file": last_raw, "cursor": cursor}
            _save_state(st)

        # status line
        try:
            if df_out.empty:
                ultimo_preco = None
                ultimo_ts = ""
            else:
                _tail = df_out.tail(5000)
                _ok = _tail[_tail["price"] > 1000.0]
                if _ok.empty:
                    ultimo_preco = None
                    ultimo_ts = ""
                else:
                    ultimo_preco = float(_ok["price"].iloc[-1])
                    ultimo_ts = str(_ok["ts"].iloc[-1])
            vol = int(df_out["qty"].tail(5000).sum()) if not df_out.empty else 0  # proxy
        except Exception:
            ultimo_preco = None
            ultimo_ts = ""
            vol = 0

        # linhas do bruto = new_cursor (total do arquivo)
        print(f"{os.path.basename(raw)} | {datetime.fromtimestamp(mtime).strftime('%H:%M:%S')} | "
              f"{new_cursor:,}".replace(",", ".") + f" | {vol:,}".replace(",", ".") +
              f" | {('%.2f' % ultimo_preco) if ultimo_preco is not None else ''} | "
              f"{ultimo_ts.split(' ')[1] if ultimo_ts else ''}")

        time.sleep(POLL_SEC)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[OK] Encerrado pelo usuário.")
