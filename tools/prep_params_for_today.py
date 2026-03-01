# -*- coding: utf-8 -*-
"""
tools/prep_params_for_today.py
Gera logs/params_active.json com viés inicial por horário (TOD), noise e epsilon,
usando o DOLPRO_<dd>_<mm>_<yyyy>.csv do dia útil anterior (ou o último disponível).

Requisitos: pandas, numpy e o módulo DOLPRO_clean.py na pasta ROOT.
"""

import os, re, glob, json
from datetime import datetime, timedelta, date, time as dtime
import numpy as np
import pandas as pd
import sys

ROOT = r"C:\Projetos\RoboMiniDolar"
PARAMS_OUT = os.path.join(ROOT, "logs", "params_active.json")

TOD_WINDOWS = [
    ("abertura", "09:01", "09:30"),
    ("manha",    "09:30", "11:30"),
    ("almoco",   "11:30", "14:30"),
    ("tarde",    "14:30", "17:00"),
]

# ===== Helpers =====
def _is_weekday(dt: date) -> bool:
    # 0=Mon ... 4=Fri
    return dt.weekday() <= 4

def _prev_business_day(ref: date) -> date:
    d = ref - timedelta(days=1)
    while not _is_weekday(d):
        d -= timedelta(days=1)
    return d

def _fmt_dolpro_filename(d: date) -> str:
    return f"DOLPRO_{d.day:02d}_{d.month:02d}_{d.year}.csv"

def _pick_source_file():
    """Tenta ontem útil; se não existir, pega o último DOLPRO_*.csv anterior a hoje."""
    today = datetime.now().date()
    target = _prev_business_day(today)
    pth = os.path.join(ROOT, _fmt_dolpro_filename(target))
    if os.path.exists(pth):
        return pth, target

    # Fallback: último DOLPRO_*.csv (por mtime), mas anterior a hoje
    files = []
    for f in glob.glob(os.path.join(ROOT, "DOLPRO_*.csv")):
        try:
            mtime = os.path.getmtime(f)
            files.append((mtime, f))
        except Exception:
            pass
    files.sort()
    files = [f for _, f in files if True]
    if not files:
        return None, None
    # último disponível
    return files[-1], None

def _normalize_time_string(h: str) -> str:
    if h is None: return ""
    t = str(h).strip()
    m = re.match(r"^(.*\d)([,\.:])(\d{1,6})$", t)
    if m: t = f"{m.group(1)}.{m.group(3)}"
    return re.sub(r"\s+", " ", t)

def _series_1s_from_dolpro(path: str) -> pd.DataFrame:
    """Lê o DOLPRO bruto com o DOLPRO_clean.py e devolve série de 1s com Preco_last, Vol, Delta, tick."""
    sys.path.insert(0, ROOT)
    import DOLPRO_clean as g

    df_any = None
    for k in range(6):
        try:
            if hasattr(g, "_read_tail"):
                df_any = g._read_tail(path, 900_000)
            else:
                df_any, _ = g._read_best(path)
            break
        except PermissionError:
            import time; time.sleep(0.1)
        except Exception:
            try:
                df_any, _ = g._read_best(path); break
            except Exception:
                import time; time.sleep(0.1)
    if df_any is None or df_any.empty:
        return pd.DataFrame(columns=["ts","Preco_last","Vol","Delta","tick"])

    def _safe(i):
        return df_any.iloc[:, i].astype(str) if i < df_any.shape[1] else pd.Series([""]*len(df_any), dtype="object")

    out = pd.DataFrame({
        "Hora": _safe(0), "Tipo": _safe(1), "Preco_raw": _safe(2), "Quantidade_raw": _safe(3),
        "Codigo_Agressao_raw": _safe(4) if df_any.shape[1] >= 5 else "",
        "Agente": _safe(6) if df_any.shape[1] >= 7 else "",
    })

    out["Quantidade"] = out["Quantidade_raw"].map(g._parse_quantidade_tolerante)
    out["Preco"]      = out["Preco_raw"].map(g._parse_preco_qualquer)

    cat = out["Tipo"].map(g._normalizar_tipo).astype(str).str.upper().str.strip()

    def _to_int_try(s):
        try: return int(float(str(s).replace(",",".").strip()))
        except: return None
    cod = out["Codigo_Agressao_raw"].map(_to_int_try)

    mask_na = (cat == "") | (cat == "TRADE")
    cat[mask_na & (cod == 1)] = "COMPRADOR"
    cat[mask_na & (cod == 2)] = "VENDEDOR"
    cat[mask_na & ~((cod == 1) | (cod == 2))] = "TRADE"

    still_trade = (cat == "TRADE")
    tipo_txt = out["Tipo"].astype(str).str.lower()
    cat[still_trade & tipo_txt.str.contains("compre", na=False)] = "COMPRADOR"
    cat[still_trade & tipo_txt.str.contains("vend",  na=False)] = "VENDEDOR"

    ag = out["Agente"].astype(str).str.upper()
    cat[(cat == "TRADE") & ag.str.contains("COMPRADOR", na=False)] = "COMPRADOR"
    cat[(cat == "TRADE") & ag.str.contains("VENDEDOR",  na=False)] = "VENDEDOR"

    out["Categoria"] = cat

    def _parse_hora(h: str):
        t = _normalize_time_string(h)
        for fmt in ("%H:%M:%S.%f","%H:%M:%S"):
            try:
                dt = datetime.strptime(t, fmt)
                base = datetime.now().date()
                return datetime.combine(base, dt.time())
            except: pass
        m = re.search(r"(\d{2}:\d{2}:\d{2})", t)
        if m:
            base = datetime.now().date()
            return datetime.combine(base, datetime.strptime(m.group(1), "%H:%M:%S").time())
        return None

    out["ts"] = out["Hora"].map(_parse_hora)
    out = out.dropna(subset=["Preco","Quantidade","ts"]).copy()

    # Restrições: excluir leilão/RLP pelo texto
    tipo = out["Tipo"].astype(str).str.lower()
    agnt = out["Agente"].astype(str).str.lower()
    out = out.loc[~(tipo.str.contains("leil",na=False) | agnt.str.contains("leil",na=False))]
    out = out.loc[~(tipo.str.contains("rlp",na=False)  | agnt.str.contains("rlp",na=False))]

    # Série 1s
    s = out.copy()
    s["delta"] = np.where(s["Categoria"].eq("COMPRADOR"), s["Quantidade"],
                 np.where(s["Categoria"].eq("VENDEDOR"), -s["Quantidade"], 0))
    s = s.set_index("ts").sort_index()
    res = s.resample("1s").agg(
        Preco=("Preco","last"), Vol=("Quantidade","sum"), Delta=("delta","sum")
    ).rename(columns={"Preco":"Preco_last"}).reset_index()
    res["Preco_last"] = res["Preco_last"].ffill()
    res[["Vol","Delta"]] = res[["Vol","Delta"]].fillna(0)
    res["tick"] = (res["Preco_last"]*2).round().astype(int)
    return res

def _slice_bucket(df1s: pd.DataFrame, label: str, hhmm1: str, hhmm2: str) -> pd.DataFrame:
    if df1s.empty: return df1s.iloc[0:0]
    day = df1s["ts"].dt.date.iloc[0]
    h1, m1 = map(int, hhmm1.split(":"))
    h2, m2 = map(int, hhmm2.split(":"))
    b1 = datetime.combine(day, dtime(h1, m1))
    b2 = datetime.combine(day, dtime(h2, m2))
    return df1s[(df1s["ts"]>=b1) & (df1s["ts"]<=b2)].copy()

def _pctl(a, q):
    a = np.asarray(a, dtype=float)
    a = a[~np.isnan(a)]
    if a.size == 0: return None
    return float(np.percentile(a, q))

def _calc_noise(df1s: pd.DataFrame):
    # flips em janela curta de NOISE_S=3s; range de ticks; stale runlength
    if df1s.empty: return dict(N_f=6, N_rng=2, stale=6)
    NOISE_S = 3
    flips_all = []
    rng_all   = []
    # stale: run length do mesmo tick
    tks = df1s["tick"].astype(int).values
    if tks.size == 0: return dict(N_f=6, N_rng=2, stale=6)
    # flips/range
    for i in range(NOISE_S, len(tks)):
        seg = tks[i-NOISE_S:i+1]
        flp, rng = 0, int(seg.max()-seg.min())
        for j in range(2, len(seg)):
            a = seg[j-1]-seg[j-2]; b = seg[j]-seg[j-1]
            if a==0 or b==0: continue
            if (a>0 and b<0) or (a<0 and b>0): flp += 1
        flips_all.append(flp); rng_all.append(rng)
    p80_flips = int(round(np.percentile(flips_all, 80))) if flips_all else 6
    p80_flips = max(4, min(8, p80_flips))
    p80_rng   = int(round(np.percentile(rng_all, 80))) if rng_all else 2
    p80_rng   = max(2, min(4, p80_rng))
    # stale ~ p75 do run de igualdade no final
    stale = 1
    run=1
    for i in range(len(tks)-2, -1, -1):
        if tks[i]==tks[i+1]: run += 1
        else:
            stale = max(stale, run)
            run = 1
    stale = max(stale, run)
    stale = max(4, min(10, int(stale)))
    return dict(N_f=p80_flips, N_rng=p80_rng, stale=stale)

def _bucket_params(df_sub: pd.DataFrame):
    """Retorna RR_min, Delta_min, Vol_min_pctl, TP para um bucket."""
    if df_sub.empty:
        return 2.5, 450, 60, 4

    # Δ5s = média móvel 5s de Delta; usar p65 do |Δ5|
    d5 = df_sub["Delta"].rolling(5, min_periods=1).mean().abs().values
    d_p65 = int(round(np.percentile(d5, 65))) if d5.size else 450
    d_p65 = max(250, min(1200, d_p65))

    # Vol5s pctl: trabalhamos com percentil alvo, não volume absoluto
    v5 = df_sub["Vol"].rolling(5, min_periods=1).sum().values
    v_med = float(np.median(v5)) if v5.size else 0.0
    # alvo base = 60; se o dia foi pesado, sobe para 65~70
    vol_target = 60
    if v_med > 7000: vol_target = 70
    elif v_med > 5000: vol_target = 65

    # Tendência: slope60 médio do bucket
    tks = df_sub["tick"].astype(int).values
    slope60 = 0
    if tks.size >= 60:
        slope60 = int(tks[-1] - tks[-60])

    # RR base por horário costuma ficar mais alto em “almoço”
    rr_base = 2.5
    # reforço por tendência/fluxo
    if abs(slope60) >= 8 and d_p65 >= 600:
        rr_base = 2.6
    # TP: 4 (padrão); 5 se “pesado e tendencioso”
    tp = 4
    if vol_target >= 70 and abs(slope60) >= 8 and d_p65 >= 650:
        tp = 5

    return float(rr_base), int(d_p65), int(vol_target), int(tp)

def main():
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    path, ref_day = _pick_source_file()
    if not path or not os.path.exists(path):
        print(f"[prep] Nenhum DOLPRO_*.csv encontrado em {ROOT}. Gerando defaults.")
        params = {
            "tod": {},
            "noise": {"NOISE_MAX_FLIPS": 6, "NOISE_MAX_RANGE": 2, "STALE_TICKS": 6},
            "epsilon": {"EPSILON_START": 0.15, "EPSILON_END": 0.03},
            "meta": {"source": None, "generated_at": datetime.now().isoformat()}
        }
        with open(PARAMS_OUT, "w", encoding="utf-8") as f:
            json.dump(params, f, ensure_ascii=False, indent=2)
        print(f"[prep] Gravado defaults em {PARAMS_OUT}")
        return

    df1s = _series_1s_from_dolpro(path)
    if df1s.empty:
        print(f"[prep] Arquivo {os.path.basename(path)} vazio. Saindo com defaults.")
        params = {
            "tod": {},
            "noise": {"NOISE_MAX_FLIPS": 6, "NOISE_MAX_RANGE": 2, "STALE_TICKS": 6},
            "epsilon": {"EPSILON_START": 0.15, "EPSILON_END": 0.03},
            "meta": {"source": os.path.basename(path), "generated_at": datetime.now().isoformat(), "warn": "empty"}
        }
        with open(PARAMS_OUT, "w", encoding="utf-8") as f:
            json.dump(params, f, ensure_ascii=False, indent=2)
        print(f"[prep] Gravado defaults em {PARAMS_OUT}")
        return

    # Calcula params por bucket
    tod = {}
    for name, h1, h2 in TOD_WINDOWS:
        sub = _slice_bucket(df1s, name, h1, h2)
        rr, dmin, vmin_pctl, tp = _bucket_params(sub)
        tod[name] = {"RR_min": rr, "Delta_min": dmin, "Vol_min": vmin_pctl, "TP": tp}

    nz = _calc_noise(df1s)

    params = {
        "tod": tod,
        "noise": {
            "NOISE_MAX_FLIPS": int(nz["N_f"]),
            "NOISE_MAX_RANGE": int(nz["N_rng"]),
            "STALE_TICKS": int(nz["stale"]),
        },
        "epsilon": {"EPSILON_START": 0.15, "EPSILON_END": 0.03},
        "meta": {
            "source": os.path.basename(path),
            "ref_day": (ref_day.isoformat() if isinstance(ref_day, date) else None),
            "generated_at": datetime.now().isoformat()
        }
    }

    with open(PARAMS_OUT, "w", encoding="utf-8") as f:
        json.dump(params, f, ensure_ascii=False, indent=2)

    # resumo amigável no console
    print("=== params_active.json ===")
    for name in ["abertura","manha","almoco","tarde"]:
        if name in tod:
            v = tod[name]
            print(f"- {name:8s}: RR>={v['RR_min']:.1f}  Δ>={v['Delta_min']}  Vol_pctl>={v['Vol_min']}  TP={v['TP']}")
    print(f"- noise   : flips<={params['noise']['NOISE_MAX_FLIPS']}  range<={params['noise']['NOISE_MAX_RANGE']}  stale<{params['noise']['STALE_TICKS']}")
    print(f"- epsilon : {params['epsilon']['EPSILON_START']} → {params['epsilon']['EPSILON_END']}")
    print(f"Gravado em: {PARAMS_OUT}")

if __name__ == "__main__":
    main()
