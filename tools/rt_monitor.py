# -*- coding: utf-8 -*-
"""
Painel — RoboMiniDolar (RT)
- Mostra regime/viés atual (de rt_auto_adapt.csv)
- Indicadores dos últimos 10 minutos:
    * Pivôs detectados (rt_pivos_debug.csv)
    * Candidatos aceitos (rt_multi_candidates.csv)
    * Barramentos por motivo (rt_multi_noentry.csv)
    * Estatísticas simples de stop/take (medianas)
- Heurísticas de sugestão de ajuste (apenas texto; não altera o robô)

Recursos:
- Janela redimensionável (Tkinter) com grid e fontes responsivas
- Atualização não bloqueante (after-loop)
- Leitura resiliente dos CSVs (delimiter=';', retry leve p/ PermissionError)
- **Novo**: posicionamento multi-monitores via argumentos (--monitor/--x/--y/--width/--height)
"""

import os, sys, csv, time, argparse
from collections import Counter
from datetime import datetime, timedelta
import tkinter as tk
from tkinter import ttk

# ===================== CONFIG =====================

ROOT = r"C:\Projetos\RoboMiniDolar"  # ajuste se necessário

CSV_ADAPT       = os.path.join(ROOT, "rt_auto_adapt.csv")
CSV_PIVOS_DEBUG = os.path.join(ROOT, "rt_pivos_debug.csv")
CSV_CANDIDATES  = os.path.join(ROOT, "rt_multi_candidates.csv")
CSV_NOENTRY     = os.path.join(ROOT, "rt_multi_noentry.csv")

WINDOW_TITLE    = "Painel — RoboMiniDolar (RT)"
REFRESH_MS      = 1000      # período de atualização (ms)
LOOKBACK_MIN    = 10        # janela de análise (min)
MAX_LINES_READ  = 120000    # limite defensivo de linhas por arquivo
CSV_SEP         = ";"       # separador padrão dos CSVs do projeto

# ================== FUNÇÕES ÚTEIS =================

def _safe_open(path, mode="r", encoding="utf-8", retries=6, sleep=0.05):
    """Abre arquivo com pequenos retries para contornar lock do Windows."""
    last_err = None
    for _ in range(max(1, retries)):
        try:
            return open(path, mode, encoding=encoding, newline="")
        except PermissionError as e:
            last_err = e
            time.sleep(sleep)
        except FileNotFoundError:
            return None
        except Exception as e:
            last_err = e
            break
    if last_err:
        # silencioso: o painel não deve travar por I/O
        return None
    return None

def _tail_read_csv(path, expected_cols=None):
    """
    Lê csv (se existir) retornando lista de dicts.
    Faz uma leitura simples linha-a-linha (sem pandas),
    com limite de linhas para evitar I/O pesado.
    """
    f = _safe_open(path, "r", encoding="utf-8")
    if not f:
        return []

    try:
        # Contagem rápida de linhas (para tail)
        try:
            size = os.path.getsize(path)
            if size > 3_000_000:  # ~3MB
                try:
                    f.seek(max(0, size - 1_500_000))
                except Exception:
                    pass
        except Exception:
            pass

        reader = csv.DictReader(f, delimiter=CSV_SEP)
        rows = []
        for _, row in enumerate(reader):
            rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items()})
            if len(rows) >= MAX_LINES_READ:
                rows = rows[-MAX_LINES_READ//2:]
        if expected_cols:
            filtered = []
            for r in rows:
                filtered.append({k: r.get(k, "") for k in expected_cols})
            rows = filtered
        return rows
    except Exception:
        return []
    finally:
        try: f.close()
        except Exception: pass

def _parse_dt_hora(data_str, hora_str):
    """
    Constrói datetime a partir das colunas 'Data' (dd/mm/yyyy) e 'Hora' (HH:MM:SS).
    Retorna None em caso de falha.
    """
    try:
        d = datetime.strptime(str(data_str), "%d/%m/%Y").date()
        t = datetime.strptime(str(hora_str), "%H:%M:%S").time()
        return datetime.combine(d, t)
    except Exception:
        return None

def _within_window(dt_obj, now=None, minutes=LOOKBACK_MIN):
    if not dt_obj:
        return False
    now = now or datetime.now()
    return (now - dt_obj) <= timedelta(minutes=minutes)

# ================= LEITURAS / MÉTRICAS ===============

def read_regime():
    """
    Lê a última linha de rt_auto_adapt.csv e retorna:
      {'regime': str, 'RR_min': float, 'Delta_min': int, 'Vol_min': int, 'Hora': 'HH:MM:SS'}
    Se vazio/erro, retorna defaults.
    """
    rows = _tail_read_csv(CSV_ADAPT)
    if not rows:
        return {"regime": "unknown", "RR_min": 2.5, "Delta_min": 450, "Vol_min": 0, "Hora": "--:--:--"}
    last = rows[-1]
    try:
        regime = (last.get("Regime") or "").strip()
        rr     = float(str(last.get("RR_min","2.5")).replace(",", "."))
        dmin   = int(float(str(last.get("Delta_min","450")).replace(",", ".")))
        vmin   = int(float(str(last.get("Vol_min","0")).replace(",", ".")))
        hora   = (last.get("Hora") or "--:--:--").strip()
        return {"regime": regime or "unknown", "RR_min": rr, "Delta_min": dmin, "Vol_min": vmin, "Hora": hora}
    except Exception:
        return {"regime": "unknown", "RR_min": 2.5, "Delta_min": 450, "Vol_min": 0, "Hora": "--:--:--"}

def read_pivos_10min():
    """
    Conta pivôs dos últimos 10 minutos a partir de rt_pivos_debug.csv.
    """
    rows = _tail_read_csv(CSV_PIVOS_DEBUG)
    now = datetime.now()
    cnt = 0
    for r in rows:
        dt = _parse_dt_hora(r.get("Data"), r.get("Hora_pivo"))
        if _within_window(dt, now):
            cnt += 1
    return cnt

def read_candidates_10min():
    """
    Lê candidates (rt_multi_candidates.csv) e retorna:
      count, stop_mediana (ticks) ou '-', take_mediana (ticks) ou '-'
    """
    rows = _tail_read_csv(CSV_CANDIDATES)
    now = datetime.now()
    stops, takes = [], []
    n = 0
    for r in rows:
        dt = _parse_dt_hora(r.get("Data"), r.get("Hora"))
        if not _within_window(dt, now):
            continue
        n += 1
        try:
            st = int(float((r.get("Stop_ticks") or "0").replace(",", ".")))
            tk = int(float((r.get("Take_ticks") or "0").replace(",", ".")))
            if st > 0: stops.append(st)
            if tk > 0: takes.append(tk)
        except Exception:
            pass
    def median(lst):
        if not lst: return "-"
        s = sorted(lst); m = len(s)//2
        return s[m] if len(s)%2==1 else round((s[m-1]+s[m])/2)
    return n, median(stops), median(takes)

def read_noentry_10min():
    """
    Lê rt_multi_noentry.csv, conta barramentos por motivo nos últimos 10 min.
    Retorna um Counter: {motivo: qtd}
    """
    rows = _tail_read_csv(CSV_NOENTRY)
    now = datetime.now()
    c = Counter()
    for r in rows:
        dt = _parse_dt_hora(r.get("Data"), r.get("Hora"))
        if not _within_window(dt, now):
            continue
        motivo = (r.get("Motivo") or "").strip()
        if motivo:
            c[motivo] += 1
    return c

# ================ HEURÍSTICAS TEXTO =================

def build_suggestions(regime_info, piv_count, cand_count, noentry_counter, stop_med, take_med):
    """
    Gera um bloco de sugestões textuais (não mudo setup).
    """
    lines = []
    reg = regime_info.get("regime","unknown")
    rr  = regime_info.get("RR_min", 2.5)
    dmin= regime_info.get("Delta_min", 450)
    vmin= regime_info.get("Vol_min", 0)

    # 1) regime
    if reg == "unknown":
        lines.append("• Regime 'unknown' — verifique ~1–2min de dados válidos (warm-up/EXCLUIR_*, horário).")

    # 2) muitos barramentos por RR_GUARD vs MOMENTUM_GATE
    if noentry_counter:
        top = noentry_counter.most_common(2)
        for motivo, q in top:
            if motivo == "RR_GUARD":
                lines.append("• Muitos pivôs e nenhum candidato por RR_GUARD → room curto vs. stop. "
                             "Avaliar ↓ PIVO_MIN_TICKS (-1) OU RR_min≈2.2 (temporário).")
            if motivo == "MOMENTUM_GATE":
                lines.append("• MOMENTUM_GATE recorrente + Δ5/Vol baixos. "
                             "Afrouxar Delta_min/Vol_min ou manter filtro (opera menos; ruído alto).")

    # 3) sem candidatos
    if piv_count > 0 and cand_count == 0:
        lines.append("• Pivôs detectados mas nenhum candidato aceito no período. "
                     "Checar latência de dados/ENTRY_MAX_LATENCY_S e filtros ativos (vento de cauda).")

    # 4) stop/take medianos
    if stop_med != "-" and take_med != "-":
        try:
            rr_med = (take_med / max(1, stop_med))
            if rr_med < 2.5:
                lines.append(f"• Medianas stop/take sugerem RR≈{rr_med:.2f} (<2.5). "
                             "Cuidado com targets curtos; ajuste filtros para melhor room.")
        except Exception:
            pass

    # 5) resumo do viés
    lines.append(f"• Viés atual: regime={reg} | RR_min={rr} Δ_min={dmin} Vol_min={vmin}. "
                 "Use como referência para afinar temporariamente.")
    return "\n".join(lines) if lines else "• Sem recomendações no momento."

# ================== SUPORTE A MONITORES ==================

def _list_monitors_windows():
    """
    Retorna lista de monitores como [(left, top, right, bottom), ...] usando WinAPI.
    Se falhar (ou não for Windows), retorna lista vazia.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(ctypes.wintypes.RECT), ctypes.c_double)

        monitors = []

        def _cb(hMonitor, hdcMonitor, lprcMonitor, dwData):
            r = lprcMonitor.contents
            monitors.append((r.left, r.top, r.right, r.bottom))
            return 1

        cb = MONITORENUMPROC(_cb)
        user32.EnumDisplayMonitors(0, 0, cb, 0)
        return monitors
    except Exception:
        return []

def _compute_geometry(args, root: tk.Tk) -> str:
    """
    Calcula string geometry "WxH+X+Y" com base em --monitor/--x/--y/--width/--height.
    Fallback robusto: se der algo errado, retorna "WxH".
    """
    width  = int(args.width or 900)
    height = int(args.height or 520)

    try:
        mons = _list_monitors_windows()
        if mons and args.monitor:
            idx = max(1, int(args.monitor)) - 1
            if 0 <= idx < len(mons):
                l, t, r, b = mons[idx]
                mx, my = int(l), int(t)
                x = mx + int(args.x or 40)
                y = my + int(args.y or 40)
                return f"{width}x{height}+{x}+{y}"
        # Sem monitores (ou monitor inválido): usa posição relativa ao display atual
        if args.x is not None and args.y is not None:
            x = int(args.x); y = int(args.y)
            return f"{width}x{height}+{x}+{y}"
    except Exception:
        pass

    return f"{width}x{height}"

# ================== INTERFACE (Tk) ==================

class PanelApp:
    def __init__(self, root, geometry_str: str):
        self.root = root
        self.root.title(WINDOW_TITLE)
        try:
            self.root.geometry(geometry_str)
        except Exception:
            self.root.geometry("900x520")
        self.root.minsize(680, 380)
        self.root.configure(bg="#1c1c1c")

        # Estilos
        self.font_title  = ("Consolas", 12, "bold")
        self.font_block  = ("Consolas", 11)
        self.font_small  = ("Consolas", 10)

        # Layout base
        self.root.grid_rowconfigure(0, weight=0)
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_rowconfigure(2, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

        # Bloco 1 — Regime
        f1 = ttk.Frame(self.root, padding=6)
        f1.grid(row=0, column=0, sticky="nsew")
        self.lbl_regime = tk.Text(f1, height=2, wrap="word", font=self.font_title, bg="#101010", fg="#e6e6e6", relief="flat")
        self.lbl_regime.pack(fill="x")
        self._decorate(self.lbl_regime)

        # Bloco 2 — Métricas últimos 10 min
        f2 = ttk.Frame(self.root, padding=6)
        f2.grid(row=1, column=0, sticky="nsew")
        f2.grid_rowconfigure(0, weight=1); f2.grid_columnconfigure(0, weight=1)

        self.txt_mid = tk.Text(f2, wrap="word", font=self.font_block, bg="#0f0f0f", fg="#dcdcdc")
        self._decorate(self.txt_mid)
        scroll_mid = ttk.Scrollbar(f2, command=self.txt_mid.yview)
        self.txt_mid.configure(yscrollcommand=scroll_mid.set)
        self.txt_mid.grid(row=0, column=0, sticky="nsew")
        scroll_mid.grid(row=0, column=1, sticky="ns")

        # Bloco 3 — Sugestões
        f3 = ttk.Frame(self.root, padding=6)
        f3.grid(row=2, column=0, sticky="nsew")
        f3.grid_rowconfigure(0, weight=1); f3.grid_columnconfigure(0, weight=1)

        self.txt_sug = tk.Text(f3, wrap="word", font=self.font_block, bg="#0f0f0f", fg="#dcdcdc")
        self._decorate(self.txt_sug)
        scroll_sug = ttk.Scrollbar(f3, command=self.txt_sug.yview)
        self.txt_sug.configure(yscrollcommand=scroll_sug.set)
        self.txt_sug.grid(row=0, column=0, sticky="nsew")
        scroll_sug.grid(row=0, column=1, sticky="ns")

        # Primeira atualização imediata
        self._refresh()

    def _decorate(self, widget):
        widget.configure(insertbackground="#ffffff", spacing1=2, spacing2=1)
        widget.configure(borderwidth=1, relief="flat")

    def _set_text(self, widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _refresh(self):
        try:
            # 1) Regime/viés atual
            regime = read_regime()
            regime_line = (f"Regime={regime['regime']} |  RR_min={regime['RR_min']} Δ_min={regime['Delta_min']} "
                           f"Vol_min={regime['Vol_min']}  |  Hora={regime['Hora']}")
            self._set_text(self.lbl_regime, regime_line)

            # 2) Métricas janela
            piv = read_pivos_10min()
            cand_count, stop_med, take_med = read_candidates_10min()
            noentry = read_noentry_10min()

            mid_lines = []
            mid_lines.append("Últimos 10 min — Pivôs / Candidatos / Barramentos")
            mid_lines.append("")
            mid_lines.append(f"Pivôs detectados: {piv:<6}   |   Candidatos ACEITOS: {cand_count:<4}   |   "
                             f"stop_med={stop_med},  take_med={take_med}")
            mid_lines.append("")
            mid_lines.append("Barramentos por motivo:")
            if not noentry:
                mid_lines.append("  (nenhum nos últimos 10 min)")
            else:
                for mot, q in noentry.most_common():
                    mid_lines.append(f"  - {mot}: {q}")
            self._set_text(self.txt_mid, "\n".join(mid_lines))

            # 3) Sugestões
            sug = build_suggestions(regime, piv, cand_count, noentry, stop_med, take_med)
            sug_block = "Sugestões (heurísticas, não alteram nada)\n\n" + sug
            self._set_text(self.txt_sug, sug_block)

        except Exception as e:
            # Nunca travar a UI
            self._set_text(self.txt_sug, f"Sugestões (heurísticas, não alteram nada)\n\n[erro no painel] {e!r}")

        # reagendar
        self.root.after(REFRESH_MS, self._refresh)

# ========================= MAIN =========================

def _parse_args(argv=None):
    p = argparse.ArgumentParser(add_help=False)
    # posicionamento
    p.add_argument("--monitor", type=int, default=None, help="Monitor (1=principal).")
    p.add_argument("--x", type=int, default=None, help="Deslocamento X dentro do monitor.")
    p.add_argument("--y", type=int, default=None, help="Deslocamento Y dentro do monitor.")
    p.add_argument("--width",  type=int, default=None, help="Largura da janela (px).")
    p.add_argument("--height", type=int, default=None, help="Altura da janela (px).")
    # permitir que o .bat passe coisas desconhecidas sem quebrar
    try:
        args, _ = p.parse_known_args(argv)
    except SystemExit:
        # Em caso de erro, volta defaults silenciosamente
        class _A: pass
        args = _A(); args.monitor=None; args.x=None; args.y=None; args.width=None; args.height=None
    return args

def main():
    # Checagem simples de pasta
    if not os.path.isdir(ROOT):
        print(f"[AVISO] Pasta ROOT não encontrada: {ROOT}")

    args = _parse_args(sys.argv[1:])

    # Sobe UI
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "vista" in style.theme_names(): style.theme_use("vista")
    except Exception:
        pass

    geom = _compute_geometry(args, root)
    PanelApp(root, geometry_str=geom)
    root.mainloop()

if __name__ == "__main__":
    main()
