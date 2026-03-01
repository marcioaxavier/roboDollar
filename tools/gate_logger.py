# -*- coding: utf-8 -*-
# tools/gate_logger.py — grava cada avaliação de gate em logs/gate_trace.csv

import os, csv, datetime

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
LOGDIR = os.path.join(ROOT, "logs")
LOGPATH = os.path.join(LOGDIR, "gate_trace.csv")
HEADER = ["Data","Hora","Gate","OK","Side","RR","Delta5","Vol5","Slope15","Slope60","Regime","Key","Obs"]

def _fmt(x):
    if x is None: return ""
    try:
        if isinstance(x, int): return x
        return round(float(x), 2)
    except:
        return x

def log_gate(gate, ok, side=None, rr=None, d5=None, vol5=None, sl15=None, sl60=None,
             regime=None, key=None, obs=""):
    os.makedirs(LOGDIR, exist_ok=True)
    need_header = (not os.path.exists(LOGPATH)) or (os.path.getsize(LOGPATH) == 0)
    now = datetime.datetime.now()
    with open(LOGPATH, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        if need_header:
            w.writerow(HEADER)
        w.writerow([
            now.strftime("%d/%m/%Y"),
            now.strftime("%H:%M:%S"),
            gate, int(bool(ok)), side or "",
            _fmt(rr), _fmt(d5), _fmt(vol5),
            _fmt(sl15), _fmt(sl60),
            regime or "", key or "", (obs or "")[:120]
        ])
        f.flush()
