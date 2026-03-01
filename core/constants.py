# -*- coding: utf-8 -*-
"""
constants.py — parâmetros globais e toggles do Robô Pivôs
"""

import os
from typing import Optional

# ===== Pasta raiz =====
PASTA = r"C:\Projetos\RoboMiniDolar"

# ---------- FEATURE TOGGLES ----------
ENABLE_VENTO_DE_CAUDA = False      # manter OFF até você decidir ligar
ENABLE_BE_TARDIO      = False
ENABLE_TRAIL_TEND     = False

# DEBUG extra
DEBUG_LOG_PIVOTS_GEOM = True
DEBUG_PRINT_COUNTS    = True

# ---------- ADAPTADORES DO VENTO DE CAUDA ----------
ENABLE_VDC_MARKET_ADAPTIVE  = True
VDC_MARKET_STEP_RR          = 0.1
VDC_MARKET_STEP_DELTA       = 50
VDC_MARKET_STEP_VOL         = 300
VDC_MARKET_RR_BOUNDS        = (2.1, 2.8)
VDC_MARKET_DELTA_BOUNDS     = (150, 600)
VDC_MARKET_UPDATE_PERIOD_S  = 20

ENABLE_VDC_FEEDBACK_ADAPTIVE = True
VDC_ADAPT_PERIOD_S           = 60
VDC_LOOKBACK_MIN             = 10
VDC_RR_MIN_RANGE             = (2.1, 2.8)
VDC_DELTA_MIN_RANGE          = (150, 600)
VDC_VOL_MIN_FLOOR            = 0
VDC_STEP_RR                  = 0.1
VDC_STEP_DELTA               = 50
VDC_STEP_VOL                 = 300

# ---------- GATES ----------
ENABLE_GATE_RR       = True
ENABLE_GATE_MOMENTUM = True
ENABLE_GATE_NOISE    = True

# ---------- AUTO-AFINADOR ----------
IDLE_RECHECK_S        = 300
ADAPT_EFFECT_SECONDS  = 180
ADAPT_MIN_GAP_SECONDS = 60

# ---------- STICKY-BIAS ----------
ADAPT_STICK_ON_WIN      = True
ADAPT_STICK_MINUTES     = 45
ADAPT_STICK_TRADES      = 4
ADAPT_STICK_MAX_LOSSES  = 2
ADAPT_PROMOTE_BONUS     = 3

# ---------- WARM-UP ----------
WARMUP_READ_MIN        = 0
WARMUP_LOCK_TRADES     = 2
WARMUP_LOCK_MINUTES    = 10
WARMUP_SHOW_BANNER     = True

# ---------- MODO / PARÂMETROS GERAIS ----------
USE_LOW_LATENCY = True
HORARIO_INICIO: Optional[str] = "09:01"
HORARIO_FIM:    Optional[str] = "17:00"
EXCLUIR_LEILAO = True
EXCLUIR_RLP    = True

# ---------- S2 / DETECÇÃO ----------
PIVO_MIN_TICKS   = 2
LOOKBACK_PIVO_S  = 6 if USE_LOW_LATENCY else 12
STOP_BUFFER_TKS  = 1
STOP_MIN_TICKS   = 4
TP_MULTIPLE_S2   = 3
TIMEOUT_MIN_S2   = 180
COOLDOWN_S       = 60
SIGNAL_WINDOW_S  = 6 if USE_LOW_LATENCY else 40
ENTRY_MAX_LATENCY_S = 6 if USE_LOW_LATENCY else 35
N_OK_CONSEC_DATA = 1
MIN_SECS_IN_TRADE= 3

# Ciclo rápido
POLL_SECONDS     = 0.05
MAX_SECONDS_KEPT = 8*60*60

DAILY_TARGET_POINTS = 20.0
DAILY_STOP_POINTS   = -10.0
EXIT_WHEN_DAY_DONE  = False

# ---------- EXECUTOR / FILA ----------
USE_EXECUTOR_QUEUE       = True
QUEUE_FILE               = os.path.join(PASTA, "logs", "exec_queue.csv")
WAIT_CONFIRM_ON_ENTRY    = False
WAIT_CONFIRM_ON_FLATTEN  = True
EXEC_WAIT_TIMEOUT_S      = 2.0
EXEC_POLL_INTERVAL_S     = 0.02
FLATTEN_BEFORE_NEW_ENTRY = False
ENQUEUE_FLATTEN_ON_EXIT  = True
REENTRY_BLOCK_S          = 20

# ---------- SAÍDAS ----------
CSV_SINAIS       = os.path.join(PASTA, "rt_multi_sinais.csv")
CSV_CANDIDATES   = os.path.join(PASTA, "rt_multi_candidates.csv")
CSV_TRADES       = os.path.join(PASTA, "rt_multi_trades.csv")
CSV_DAILY        = os.path.join(PASTA, "rt_multi_daily_pnl.csv")
CSV_RESUMO       = os.path.join(PASTA, "rt_multi_resumo.csv")
CSV_PIVOS_DEBUG  = os.path.join(PASTA, "rt_pivos_debug.csv")
CSV_PIVOS_RAW    = os.path.join(PASTA, "rt_pivos_debug_raw.csv")
CSV_LATENCY      = os.path.join(PASTA, "rt_latency.csv")
CSV_NOENTRY      = os.path.join(PASTA, "rt_multi_noentry.csv")
CSV_ADAPT        = os.path.join(PASTA, "rt_auto_adapt.csv")
BANDIT_STATE     = os.path.join(PASTA, "logs", "bandit_state.json")
BANDIT_METRICS   = os.path.join(PASTA, "logs", "bandit_metrics.csv")

SUMMARY_EVERY_S  = 300
HEARTBEAT_EVERY_S= 15

ACTIONS_TO_KEY = {"BUY":"F1","SELL":"F4","FLATTEN":"F9"}

# ---------- PARÂMETROS DO "VENTO DE CAUDA" ----------
W_ROOM_S       = 90
T_SLOPE_S      = 15
MA_DELTA_S     = 5
MA_VOLUME_S    = 5
NOISE_S          = 3
NOISE_MAX_FLIPS  = 5
NOISE_MAX_RANGE  = 2

# ---------- BANDIT ----------
BANDIT_RR_MIN    = [2.2, 2.5, 2.8]
BANDIT_DELTA_MIN = [300, 450, 600]
BANDIT_VOL_PCTL  = [20, 40, 60]

EPSILON_START = 0.20
EPSILON_END   = 0.05
