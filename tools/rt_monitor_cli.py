# -*- coding: utf-8 -*-
"""
Painel híbrido (CLI) — leitura técnica + contexto (10 min)
Arquivos lidos: rt_status.csv, logs/gate_trace.csv, rt_multi_noentry.csv, rt_auto_adapt.csv
Atualiza a cada ~3s. Resiliente a arquivos ausentes/bloqueados.
"""
import os, sys, time
from datetime import datetime, timedelta
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PASTA = ROOT
CSV_STATUS = os.path.join(PASTA, "rt_status.csv")
CSV_GATE   = os.path.join(PASTA, "logs", "gate_trace.csv")
CSV_NOEN   = os.path.join(PASTA, "rt_multi_noentry.csv")
CSV_ADAPT  = os.path.join(PASTA, "rt_auto_adapt.csv")

REF_MINUTES = 10
SLEEP_SEC   = 3

def _read_csv_safe(path, sep=";", n_retry=2):
    for k in range(n_retry+1):
        try:
            if not os.path.exists(path):
                return pd.DataFrame()
            df = pd.read_csv(path, sep=sep, encoding="utf-8")
            return df
        except PermissionError:
            time.sleep(0.08 * (k + 1))
        except Exception:
            try:
                df = pd.read_csv(path, sep=sep, encoding="latin-1")
                return df
            except Exception:
                return pd.DataFrame()
    return pd.DataFrame()

def _parse_dt(d, h):
    if pd.isna(d) or pd.isna(h): return None
    s = f"{str(d).strip()} {str(h).strip()}"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"):
        try: return datetime.strptime(s, fmt)
        except: pass
    return None

def _clear():
    os.system("cls" if os.name == "nt" else "clear")

def _last_row(df):
    return df.iloc[-1] if (isinstance(df, pd.DataFrame) and not df.empty) else None

def _fmt(v, none="—"):
    try:
        return none if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)
    except Exception:
        return none

def _now():
    return datetime.now().strftime("%H:%M:%S")

def main():
    print("Painel — RoboMiniDolar (RT/CLI)\n")

    while True:
        try:
            st = _read_csv_safe(CSV_STATUS)
            srow = _last_row(st)

            if srow is not None:
                reg   = srow.get("regime", "unknown")
                key   = srow.get("bandit_key", "")
                rr    = srow.get("RR_min", "")
                dmin  = srow.get("Delta_min", "")
                vmin  = srow.get("Vol_min", "")
                tp    = srow.get("tp_mult", "")
                stopb = srow.get("stop_base", "")
                latmx = srow.get("lat_max", "")
                sticky= srow.get("sticky","OFF")
                warm  = srow.get("warmup","READING")

                tick  = srow.get("tick","-")
                s15   = srow.get("slope15","-")
                s60   = srow.get("slope60","-")
                d5    = srow.get("delta_ma5","-")
                v5    = srow.get("vol5","-")
                flips = srow.get("flips","-")
                rng   = srow.get("rng","-")
            else:
                reg=key=rr=dmin=vmin=tp=stopb=latmx=sticky=warm=tick=s15=s60=d5=v5=flips=rng="—"

            t_now = datetime.now()
            t_from = t_now - timedelta(minutes=REF_MINUTES)

            gt = _read_csv_safe(CSV_GATE)
            ok_cnt = nok_cnt = 0
            top_blocks = []
            if not gt.empty:
                gt["_dt"] = gt.apply(lambda r: _parse_dt(r.get("Data"), r.get("Hora")), axis=1)
                gt = gt.dropna(subset=["_dt"])
                gt10 = gt[gt["_dt"] >= t_from].copy()
                if not gt10.empty:
                    ok_cnt  = int((pd.to_numeric(gt10["OK"], errors="coerce").fillna(0) > 0).sum())
                    nok_cnt = int((pd.to_numeric(gt10["OK"], errors="coerce").fillna(0) <= 0).sum())
                    blks = (
                        gt10[pd.to_numeric(gt10["OK"], errors="coerce").fillna(0) <= 0]
                        .groupby(["Gate","Detail"], dropna=False)
                        .size()
                        .sort_values(ascending=False)
                        .head(3)
                    )
                    for (gate, det), n in blks.items():
                        gate = "—" if pd.isna(gate) else str(gate)
                        det  = "—" if pd.isna(det) else str(det)
                        top_blocks.append((int(n), gate, det))

            ne = _read_csv_safe(CSV_NOEN)
            noentry_list = []
            if not ne.empty and "Hora" in ne.columns:
                ne["_dt"] = ne.apply(lambda r: _parse_dt(r.get("Data"), r.get("Hora")), axis=1)
                ne = ne.dropna(subset=["_dt"])
                ne10 = ne[ne["_dt"] >= t_from].copy()
                if not ne10.empty:
                    rs = (
                        ne10.groupby(["Motivo","Detalhe"], dropna=False)
                        .size()
                        .sort_values(ascending=False)
                        .head(3)
                    )
                    for (m, d), n in rs.items():
                        m = "—" if pd.isna(m) else str(m)
                        d = "—" if pd.isna(d) else str(d)
                        noentry_list.append((int(n), m, d))

            _clear()
            print(f"Regime={reg}  |  key={key}  |  RR_min={rr}  Δ_min={dmin}  Vol_min={vmin}  |  TP={tp}x  Stop_base={stopb}t  |  Lat_MAX={latmx}s  | sticky={sticky} warmup={warm}  | Hora={_now()}")
            print("-" * 100)
            print("Mercado agora (termômetro de fluxo):")
            print(f"  tick={tick}  |  slope15/60={s15}/{s60}  |  Δ5={d5}  vol5={v5}  |  flips={flips}  rng={rng}")
            print()

            print(f"Últimos {REF_MINUTES} min — Pivôs / Candidates / Barramentos")
            print(f"Gates: OK={ok_cnt}  |  NOK={nok_cnt}")
            if top_blocks:
                print("Barramentos por motivo:")
                for n, g, d in top_blocks:
                    print(f"  • {n}×  {g}  |  {d}")
            else:
                print("Barramentos por motivo: (nenhum nos últimos 10 min)")
            if noentry_list:
                print("Sem entrada (noentry):")
                for n, m, d in noentry_list:
                    print(f"  • {n}×  {m}  |  {d}")
            else:
                print("Sem entrada (noentry): —")
            print()

            print("Sugestões (heurísticas, não alteram nada)")
            if reg != "—":
                print(f"• Viés atual: regime={reg}. Use a chave vigente como referência: {key or '—'}.")
            ad = _read_csv_safe(CSV_ADAPT)
            if not ad.empty:
                ar = _last_row(ad)
                print(f"• AutoTune (último): {ar.get('Regime','?')} | RR_min={ar.get('RR_min','?')} Δ_min={ar.get('Delta_min','?')} Vol_min={ar.get('Vol_min','?')}")
            print()

            print(f"Fontes: rt_status.csv, logs/gate_trace.csv, rt_multi_noentry.csv, rt_auto_adapt.csv | Atualizado { _now() }")
            time.sleep(SLEEP_SEC)

        except KeyboardInterrupt:
            print("\n[CLI] Encerrado pelo usuário.")
            break
        except Exception as e:
            print(f"[CLI] erro: {repr(e)}")
            time.sleep(SLEEP_SEC)

if __name__ == "__main__":
    main()
