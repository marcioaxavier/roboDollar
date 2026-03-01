# -*- coding: utf-8 -*-
"""
robo_pivos_main.py — Robô Pivôs (modular) c/ diagnóstico verboso
"""

from __future__ import annotations
import os
import time
from datetime import datetime, timedelta
import pandas as pd

from core import constants as C
from core import loader, pivots, exec_queue, strategy, bandit, adapt, vdc


def _ensure_csv_headers():
    def _mk(path, cols):
        if not os.path.exists(path):
            pd.DataFrame(columns=cols).to_csv(path, index=False, sep=";", encoding="utf-8")
    _mk(C.CSV_SINAIS,     ["Data","Hora_pivo","Tipo","Deslocamento_ticks","tick_extremo"])
    _mk(C.CSV_CANDIDATES, ["Data","Hora","Estrategia","Simulacao","Side",
                           "Preco_entrada","Stop_ticks","Take_ticks","tick_extremo","Deslocamento_ticks"])
    _mk(C.CSV_TRADES,     ["Data","Estrategia","Simulacao","Trade","Entrada_hora","Preco_entrada","Side",
                           "Stop_ticks","Take_ticks","Saida_hora","Preco_saida","Exit_reason","Ticks","Pontos"])
    _mk(C.CSV_NOENTRY,    ["Data","Hora","Estrategia","Side","Motivo","Detalhe"])
    exec_queue.ensure_queue_file()


def _log_noentry(side: str, motivo: str, detalhe: str):
    pd.DataFrame([{
        "Data": datetime.now().strftime("%d/%m/%Y"),
        "Hora": datetime.now().strftime("%H:%M:%S"),
        "Estrategia": "S2_AGR_1x3",
        "Side": side,
        "Motivo": motivo,
        "Detalhe": detalhe
    }]).to_csv(C.CSV_NOENTRY, mode="a", header=False, index=False, sep=";", encoding="utf-8")


def _tick(p: float) -> int:
    return int(round(float(p) * 2.0))

def _pts_from_ticks(t: int) -> float:
    return float(t) / 2.0


def _arquivo_preferencial() -> str:
    arq = loader.arquivo_de_hoje(prefixo="DOLPRO")
    if not os.path.exists(arq):
        arq = loader.arquivo_de_hoje(prefixo="DOLPRO_clean")
    return arq


def main():
    os.makedirs(C.PASTA, exist_ok=True)
    _ensure_csv_headers()

    arq = _arquivo_preferencial()
    if not os.path.exists(arq):
        print("❌ Nenhum DOLPRO_*.csv / DOLPRO_clean*.csv encontrado em", C.PASTA)
        return

    print(f"📂 Arquivo monitorado: {os.path.basename(arq)}")
    print("▶️ Iniciando… (Ctrl+C para parar)")
    print(f"⚙️  LOW_LATENCY={'ON' if C.USE_LOW_LATENCY else 'OFF'} | LOOKBACK={C.LOOKBACK_PIVO_S}s | SIGNAL_WINDOW={C.SIGNAL_WINDOW_S}s")

    S2 = strategy.Strategy("S2_AGR_1x3", tp_mult=C.TP_MULTIPLE_S2, timeout_min=C.TIMEOUT_MIN_S2, real=True)
    today_key = datetime.now().strftime("%Y-%m-%d")
    band_state = bandit.load_state(today_key)

    current_day = None
    main._last_hb = 0.0
    main._last_diag = 0.0
    main._last_wu = 0.0
    main._last_seen_len = -1

    while True:
        try:
            # 1) carregar últimas linhas do arquivo
            df_raw = loader.carregar_ultimas(arq, tail=512_000)

            if not isinstance(df_raw, pd.DataFrame) or df_raw.empty:
                # Diag periódico para não “calar”
                if time.time() - main._last_diag >= 5:
                    main._last_diag = time.time()
                    try:
                        fsize = os.path.getsize(arq)
                    except Exception:
                        fsize = -1
                    print(f"[DIAG {datetime.now().strftime('%H:%M:%S')}] df_raw vazio | arquivo={os.path.basename(arq)} size={fsize} bytes")
                time.sleep(C.POLL_SECONDS)
                continue

            # Loga quando o arquivo crescer (para ter sinal de vida)
            cur_len = len(df_raw)
            if cur_len != main._last_seen_len:
                main._last_seen_len = cur_len
                print(f"[FEED {datetime.now().strftime('%H:%M:%S')}] linhas_raw={cur_len}")

            ts1s = loader.clean_to_ts1s(df_raw)
            if ts1s is None or ts1s.empty:
                if time.time() - main._last_diag >= 5:
                    main._last_diag = time.time()
                    cols = list(df_raw.columns)
                    print(f"[DIAG {datetime.now().strftime('%H:%M:%S')}] ts1s vazio | raw_cols={cols[:8]}... | amostras_raw= {min(3, len(df_raw))}")
                    try:
                        tail_show = df_raw.tail(3)
                        print(tail_show.to_string(index=False))
                    except Exception:
                        pass
                time.sleep(C.POLL_SECONDS)
                continue

            now_ts = ts1s["ts"].iloc[-1]
            now_day = now_ts.date()

            # HEARTBEAT a cada ~15s
            if time.time() - main._last_hb >= 15:
                main._last_hb = time.time()
                try:
                    ultimo_tick = int(ts1s["tick"].iloc[-1])
                except Exception:
                    ultimo_tick = -1
                vol5 = float(ts1s["Vol"].rolling(5, min_periods=1).sum().iloc[-1])
                d5 = float(ts1s["Delta"].rolling(5, min_periods=1).mean().iloc[-1])
                print(f"[HB {datetime.now().strftime('%H:%M:%S')}] 1s={len(ts1s)} tick={ultimo_tick} Vol5s={vol5:.0f} Δ5s={d5:.0f}")

            # 1.1) virada de dia
            if (current_day is None) or (now_day != current_day):
                current_day = now_day
                today_key = now_day.strftime("%Y-%m-%d")
                band_state = bandit.load_state(today_key)
                S2.reset_day()
                adapt.ADAPT = adapt.AutoAdaptState()
                vdc.VDC.last_market_update = 0.0
                vdc.VDC.last_feedback_update = 0.0
                vdc.VDC.rr_min_adj = vdc.VDC.delta_min_adj = vdc.VDC.vol_min_adj = None
                vdc.VDC.last_msg = "-"
                print(f"\n📅 Novo dia: {current_day.strftime('%d/%m/%Y')} — reset interno.\n")

            # 2) Warm-up
            if not adapt.warmup_handle(ts1s):
                if time.time() - main._last_wu >= 10:
                    main._last_wu = time.time()
                    try:
                        ends = adapt.ADAPT.warmup_end_ts
                        if ends:
                            rem = int(ends.timestamp() - time.time())
                            if rem > 0:
                                print(f"⏳ WARM-UP… libera em ~{rem}s (até {datetime.fromtimestamp(ends.timestamp()).strftime('%H:%M:%S')})")
                    except Exception:
                        pass
                time.sleep(C.POLL_SECONDS)
                continue

            # 3) Adapt “sem entrada”
            adapt.maybe_adapt_after_idle(ts1s, now_ts=datetime.now().timestamp())

            # 4) Pivôs
            rev = pivots.reversoes(ts1s)
            if rev is not None and not rev.empty:
                try:
                    print(f"[PIVOT] detectados={len(rev)} (último {pd.to_datetime(rev['ts_pivo']).max().strftime('%H:%M:%S')})")
                except Exception:
                    print(f"[PIVOT] detectados={len(rev)}")

            # 4.1) Filtro de sinais recentes
            if rev is not None and not rev.empty:
                cutoff = now_ts - pd.Timedelta(seconds=C.SIGNAL_WINDOW_S)
                novos = rev[rev["ts_pivo"] >= cutoff].copy()
            else:
                novos = pd.DataFrame()

            if novos.empty:
                time.sleep(C.POLL_SECONDS)
                continue

            # 5) Para cada sinal
            for _, r in novos.iterrows():
                tipo = str(r["Tipo"])
                side = "VENDA" if tipo == "TOP->BAIXA" else "COMPRA"
                ts_sig = pd.Timestamp(r["ts_pivo"])
                tick_ext = int(r["tick_extremo"])
                desloc = int(r["Deslocamento_ticks"])

                # Preço “ao vivo”
                try:
                    price_entry_live = float(df_raw["Preco"].dropna().iloc[-1])
                except Exception:
                    price_entry_live = float(ts1s["Preco_last"].iloc[-1])
                entry_tick = _tick(price_entry_live)

                # Stop/Take
                if side == "COMPRA":
                    stop_level_raw = tick_ext - C.STOP_BUFFER_TKS
                    stop_dist = max(C.STOP_MIN_TICKS, entry_tick - stop_level_raw)
                    stop_level = entry_tick - stop_dist
                    take_level = entry_tick + C.TP_MULTIPLE_S2 * stop_dist
                else:
                    stop_level_raw = tick_ext + C.STOP_BUFFER_TKS
                    stop_dist = max(C.STOP_MIN_TICKS, stop_level_raw - entry_tick)
                    stop_level = entry_tick + stop_dist
                    take_level = entry_tick - C.TP_MULTIPLE_S2 * stop_dist

                if not S2.can_open(ts_sig.to_pydatetime(), side):
                    continue

                # Bandit + VDC
                sticky_key = adapt.ADAPT.lock_key if adapt.ADAPT.lock_active else None
                bias = adapt.ADAPT.bias_target if (datetime.now().timestamp() < adapt.ADAPT.bias_until_ts and adapt.ADAPT.bias_target) else None
                rr_min, delta_min, vol_min, band_key = bandit.choose_bandit_set(ts1s, band_state, bias=bias, sticky_key=sticky_key)
                rr_min, delta_min, vol_min = vdc.vdc_from_market(ts1s, rr_min, delta_min, vol_min)
                rr_min, delta_min, vol_min = vdc.vdc_feedback_update(rr_min, delta_min, vol_min)

                ok_rr, det_rr = vdc.gate_rr_guard(ts1s, entry_tick, side, int(stop_dist), C.W_ROOM_S, rr_min)
                if not ok_rr:
                    print(f"[BLOCK] {side} por RR_GUARD -> {det_rr}")
                    _log_noentry(side, "RR_GUARD", det_rr)
                    continue

                ok_mom, det_mom = vdc.gate_momentum(ts1s, side, int(delta_min), int(vol_min), C.T_SLOPE_S)
                if not ok_mom:
                    print(f"[BLOCK] {side} por MOMENTUM_GATE -> {det_mom}")
                    _log_noentry(side, "MOMENTUM_GATE", det_mom)
                    continue

                ok_noise, det_noise = vdc.gate_ruido(ts1s)
                if not ok_noise:
                    print(f"[BLOCK] {side} por NOISE_GATE -> {det_noise}")
                    _log_noentry(side, "NOISE_GATE", det_noise)
                    continue

                # Logs de sinal/candidato
                pd.DataFrame([{
                    "Data": now_day.strftime("%d/%m/%Y"),
                    "Hora_pivo": pd.Timestamp(ts_sig).strftime("%H:%M:%S"),
                    "Tipo": tipo,
                    "Deslocamento_ticks": desloc,
                    "tick_extremo": tick_ext
                }]).to_csv(C.CSV_SINAIS, mode="a", header=False, index=False, sep=";", encoding="utf-8")

                pd.DataFrame([{
                    "Data": now_day.strftime("%d/%m/%Y"),
                    "Hora": pd.Timestamp(ts_sig).strftime("%H:%M:%S"),
                    "Estrategia": S2.name,
                    "Simulacao": "REAL",
                    "Side": side,
                    "Preco_entrada": round(price_entry_live, 1),
                    "Stop_ticks": int(stop_dist),
                    "Take_ticks": int(S2.tp_mult * stop_dist),
                    "tick_extremo": tick_ext,
                    "Deslocamento_ticks": desloc
                }]).to_csv(C.CSV_CANDIDATES, mode="a", header=False, index=False, sep=";", encoding="utf-8")

                motivo = f"sinal|px={price_entry_live:.1f}|rr_key={band_key}|{det_rr}|{det_mom}|{det_noise}"
                action = "BUY" if side == "COMPRA" else "SELL"
                rid = exec_queue.enqueue_exec(action,
                                              setup=f"{S2.name}_{'PIVO_FUNDO_ALTA' if side=='COMPRA' else 'PIVO_TOPO_BAIXA'}",
                                              motivo=motivo)

                print(f"🟢 {S2.name} REAL {tipo} @ {ts_sig.strftime('%H:%M:%S')} | px={price_entry_live:.1f} "
                      f"| stop={stop_level} | take={take_level} | key={band_key} | RID={rid}")

                S2.open_trade = {
                    "id": ts_sig.strftime("T%H%M%S"),
                    "ts_entry": ts_sig.to_pydatetime(),
                    "side": side,
                    "price_entry": price_entry_live,
                    "entry_tick": entry_tick,
                    "stop_level": int(stop_level),
                    "take_level": int(take_level),
                    "stop_dist": int(stop_dist),
                    "band_key": band_key,
                }
                S2.mark_open(side, ts_sig.to_pydatetime())
                adapt.ADAPT.last_entry_wall_ts = datetime.now().timestamp()

            # 13) Gestão da posição
            if S2.open_trade is not None:
                try:
                    last_price = float(df_raw["Preco"].dropna().iloc[-1])
                except Exception:
                    last_price = float(ts1s["Preco_last"].iloc[-1])
                now_tick = _tick(last_price)

                side      = S2.open_trade["side"]
                entry_tk  = int(S2.open_trade["entry_tick"])
                take_lvl  = int(S2.open_trade["take_level"])
                stop_lvl  = int(S2.open_trade["stop_level"])
                stop_dist = int(S2.open_trade["stop_dist"])
                ts_entry  = S2.open_trade["ts_entry"]

                reason = None
                if side == "COMPRA":
                    if now_tick >= take_lvl:   reason = "TAKE_1xX"
                    elif now_tick <= stop_lvl: reason = "STOP"
                else:
                    if now_tick <= take_lvl:   reason = "TAKE_1xX"
                    elif now_tick >= stop_lvl: reason = "STOP"

                if (reason is None) and (datetime.now() >= ts_entry + timedelta(minutes=S2.timeout_min)):
                    reason = "TIMEOUT"

                if reason is not None:
                    price_exit = last_price
                    exit_tick  = now_tick
                    ticks = (exit_tick - entry_tk) if side == "COMPRA" else (entry_tk - exit_tick)
                    pontos = _pts_from_ticks(int(ticks))

                    pd.DataFrame([{
                        "Data": now_day.strftime("%d/%m/%Y"),
                        "Estrategia": S2.name,
                        "Simulacao": "REAL",
                        "Trade": S2.open_trade["id"] + "-" + side,
                        "Entrada_hora": ts_entry.strftime("%H:%M:%S"),
                        "Preco_entrada": round(S2.open_trade["price_entry"], 1),
                        "Side": side,
                        "Stop_ticks": stop_dist,
                        "Take_ticks": int(S2.tp_mult * stop_dist),
                        "Saida_hora": datetime.now().strftime("%H:%M:%S"),
                        "Preco_saida": round(price_exit, 1),
                        "Exit_reason": reason,
                        "Ticks": int(ticks),
                        "Pontos": round(pontos, 1),
                    }]).to_csv(C.CSV_TRADES, mode="a", header=False, index=False, sep=";", encoding="utf-8")

                    win = (reason == "TAKE_1xX")
                    adapt.on_trade_closed(win)
                    bandit.update_bandit(band_state, S2.open_trade.get("band_key"), win)

                    S2.last_exit_ts = datetime.now()
                    S2.pnl_points_real += pontos
                    S2.open_trade = None

        except KeyboardInterrupt:
            print("\n⏹️ Encerrado pelo usuário.")
            break
        except Exception as e:
            print(f"[ERRO LOOP] {e!r}")
            time.sleep(0.2)


if __name__ == "__main__":
    main()
