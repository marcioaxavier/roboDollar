import os

# base directory for all other paths; by default the folder containing this file
BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# clean generator / data folder
PASTA_ROOT = BASE_DIR
PASTA_HIST = os.path.join(PASTA_ROOT, "historico")
OUT_CLEAN = os.path.join(PASTA_ROOT, "DOLPRO_clean.csv")
STATE_FILE = os.path.join(PASTA_ROOT, "dolpro_clean_state.json")

# where raw input files may reside (added per user request)
ATIVOS_DIR = os.path.join(PASTA_ROOT, "ativos")

# common workspace alias (used historically in some scripts)
PASTA = PASTA_ROOT

# logging & execution queue
LOGS_DIR = os.path.join(PASTA, "logs")
REPORTS = os.path.join(PASTA, "reports")
PARAMS_FILE = os.path.join(PASTA, "params_active.json")
QUEUE_FILE = os.path.join(LOGS_DIR, "exec_queue.csv")
EXEC_STATE_FILE = os.path.join(LOGS_DIR, "exec_state.json")

# tail reader constants (only used by replay_live)
TAIL_BYTES_PRIMARY = 5_242_880
TAIL_BYTES_FALLBACK = 20_971_520
MIN_TAIL_SPAN_SEC = 420

# configuration notes
# other scripts can import this module and refer to the path variables
# e.g. 'from config import OUT_CLEAN' or 'import config' and use config.LOGS_DIR
