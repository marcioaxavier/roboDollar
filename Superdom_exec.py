# superdom.py — Executor do SuperDOM (fila → F1/F4/F9)
# - Foco robusto (pygetwindow ou click-only) com cooldown.
# - Mensagens ricas com lado/preço/hora.
# - Estado/ACK em logs/exec_state.json para sincronizar com o robô.
# - Dedupe de PENDINGs e descarte de comandos "stale".
# - Grace 0.40s para ignorar FLATTEN antigo logo após BUY/SELL.
# - Leitura da fila TOLERANTE a ; ou , e cabeçalhos equivalentes.
#
# PATCH (2026-01-22) — pedido:
#   - FLATTEN envia F9 duas vezes (com intervalo curto) para garantir zeragem.
#   - Sem alterar o restante (foco/arm/pre-esc/arquitetura).

import os, time, json, argparse, re, csv
import pandas as pd
from datetime import datetime
import pyautogui

try:
    import pygetwindow as gw
except Exception:
    gw = None

BASE_DIR   = os.path.dirname(__file__)
LOGS_DIR   = os.path.join(BASE_DIR, "logs")
CONFIG_DIR = os.path.join(BASE_DIR, "config")
COORDS_FILE = os.path.join(CONFIG_DIR, "coordenadas.json")
QUEUE_FILE = os.path.join(LOGS_DIR, "exec_queue.csv")

ACTIONS = {"BUY": "f1", "SELL": "f4", "FLATTEN": "f9", "FOCUS": None}
ACTIONS_TO_KEY = {"BUY": "F1", "SELL": "F4", "FLATTEN": "F9"}

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.02

FOCUS_RETRIES = 8
POST_FOCUS_SLEEP = 0.03

_current_pos = None  # "LONG", "SHORT" ou None
_FOCUS_POINT = None  # (x,y) do superdom_focus_point (se existir)

EXEC_STATE_FILE = os.path.join(LOGS_DIR, "exec_state.json")

NEEDED_COLS = ["timestamp","action","setup","motivo","prob","ev","status"]
ALIASES = {
    "timestamp": {"timestamp", "time", "datahora", "ts"},
    "action":    {"action", "acao", "cmd"},
    "setup":     {"setup"},
    "motivo":    {"motivo", "reason", "msg", "message", "desc"},
    "prob":      {"prob", "p", "probability"},
    "ev":        {"ev", "edge", "value"},
    "status":    {"status", "state"},
}

# ------------------ Estado/ACK ------------------
def _write_exec_state(action: str, status: str):
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        with open(EXEC_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                "last_action": str(action).upper(),
                "status": str(status).upper(),
                "position": _current_pos
            }, f)
    except Exception:
        pass

def _update_position_state_after(action: str, ok_sent: bool):
    global _current_pos
    if not ok_sent:
        return
    a = str(action).upper()
    if a == "BUY":
        _current_pos = "LONG"
    elif a == "SELL":
        _current_pos = "SHORT"
    elif a == "FLATTEN":
        _current_pos = None

def _side_label_for_action(action: str):
    a = str(action).upper()
    if a == "BUY": return "Compra"
    if a == "SELL": return "Venda"
    if a == "FLATTEN":
        if _current_pos == "LONG":  return "Venda"
        if _current_pos == "SHORT": return "Compra"
        return "-"
    return "-"

def _parse_price_from_motivo(motivo: str, setup: str = "", ev: str = ""):
    """Extrai preço do texto (log only). Aceita px=..., entry_px=..., exit_px=... em motivo/setup/ev."""
    def _pick(s):
        if not s:
            return None
        m = re.search(r'(?:\bpx\b|\bentry_px\b|\bexit_px\b)\s*=\s*([0-9]+(?:[.,][0-9]+)?)', str(s), flags=re.IGNORECASE)
        if not m:
            return None
        try:
            return float(m.group(1).replace(",", "."))
        except Exception:
            return None

    for part in (motivo, setup, ev):
        px = _pick(part)
        if px is not None:
            return px
    return None

def _format_exec_message(action: str, motivo: str, setup: str = "", ev: str = ""):
    a = str(action).upper()
    key = ACTIONS_TO_KEY.get(a, "-")
    side_lbl = _side_label_for_action(a)
    px = _parse_price_from_motivo(motivo, setup, ev)
    if a == "FLATTEN":
        px_txt = f"(valor da saída: {px:.1f})" if px is not None else "(valor da saída: —)"
    else:
        px_txt = f"(valor da entrada: {px:.1f})" if px is not None else "(valor da entrada: —)"
    nowtxt = datetime.now().strftime("%H:%M:%S")
    return f"Executando: {a} (tecla {key}) ({side_lbl}) {px_txt} ({nowtxt})"

def _parse_dt(s):
    try:
        return datetime.strptime(str(s), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None

def _seconds_since(dt):
    if not dt: return 1e9
    return (datetime.now() - dt).total_seconds()

# ------------------ Coordenadas ------------------
def carregar_coordenadas(path_json: str):
    if not os.path.exists(path_json):
        raise FileNotFoundError(f"Nao encontrei {path_json}")
    with open(path_json, "r", encoding="utf-8") as f:
        return json.load(f)

def carregar_superdom_coords(cfg: dict):
    if "superdom" not in cfg:
        raise KeyError("Chave 'superdom' nao encontrada no JSON.")
    sd = cfg["superdom"]
    required = ("left","top","width","height")
    if not all(k in sd for k in required):
        raise KeyError(f"JSON incompleto; esperado {required}")
    return sd

def _get_focus_point(cfg: dict):
    """Retorna (x,y) do bloco 'superdom_focus_point' no coordenadas.json, ou None."""
    try:
        p = cfg.get("superdom_focus_point")
        if isinstance(p, dict) and "x" in p and "y" in p:
            return int(p["x"]), int(p["y"])
    except Exception:
        pass
    return None

def _arm_ladder(left: int, top: int, width: int, height: int, center_offset=None, clicks: int = 2, between_s: float = 0.06):
    """Clica no miolo do ladder para garantir que F1/F4/F9 vão para o SuperDOM (evita boleta)."""
    try:
        if _FOCUS_POINT is not None:
            cx, cy = _FOCUS_POINT
        elif center_offset is not None:
            cx = int(left) + int(center_offset[0])
            cy = int(top)  + int(center_offset[1])
        else:
            cx = int(left) + int(width * 0.50)
            cy = int(top)  + max(250, int(height * 0.45))

        for _ in range(max(1, int(clicks))):
            pyautogui.click(int(cx), int(cy))
            time.sleep(between_s)
        return True
    except Exception:
        return False

# ------------------ Focus (pygetwindow / click-only) ------------------
def localizar_superdom_window(title: str, expected_left: int, expected_top: int, tol: int = 4):
    if gw is None: return None
    try:
        wins = gw.getWindowsWithTitle(title) if title else gw.getAllWindows()
    except Exception:
        return None
    for w in wins:
        try:
            if abs(w.left - expected_left) <= tol and abs(w.top - expected_top) <= tol:
                return w
        except Exception:
            continue
    if title:
        try:
            wins = gw.getWindowsWithTitle(title)
            if wins: return wins[0]
        except Exception:
            pass
    return None

def _blind_click_title(left: int, top: int, titlebar_offset=(120,10)):
    try:
        x = int(left) + int(titlebar_offset[0])
        y = int(top)  + int(titlebar_offset[1])
        pyautogui.click(x, y)
        return True
    except Exception:
        return False

def focar_superdom_click_only(left: int, top: int, width: int, height: int, titlebar_offset=(120,10),
                             allow_inner_click=False, center_offset=None, arm_clicks: int = 2):
    ok = _blind_click_title(left, top, titlebar_offset=titlebar_offset)
    time.sleep(0.15)
    if allow_inner_click:
        _arm_ladder(left, top, width, height, center_offset=center_offset, clicks=arm_clicks)
        time.sleep(0.05)
    return ok

def focar_superdom_pygetwindow(title: str, left: int, top: int, width: int, height: int, tol: int,
                               titlebar_offset=(120,10), allow_inner_click=False, center_offset=None, arm_clicks: int = 2):
    w = localizar_superdom_window(title, left, top, tol=tol)
    if not w:
        return False
    try:
        if getattr(w, "isMinimized", False):
            w.restore()
            time.sleep(0.25)
        if not getattr(w, "isActive", False):
            try:
                w.activate()
                time.sleep(0.25)
            except Exception:
                pass

        x = int(w.left) + int(titlebar_offset[0])
        y = int(w.top)  + int(titlebar_offset[1])
        pyautogui.click(x, y)
        time.sleep(0.15)

        if allow_inner_click:
            _arm_ladder(left, top, width, height, center_offset=center_offset, clicks=arm_clicks)
            time.sleep(0.10)

        return True
    except Exception:
        return False

def click_rect_center(rect: dict):
    try:
        cx = int(rect["left"]) + int(rect["width"]) // 2
        cy = int(rect["top"])  + int(rect["height"]) // 2
        pyautogui.click(cx, cy)
        return True
    except Exception:
        return False

def enviar_tecla(tecla: str, hold_s: float = 0.03):
    try:
        pyautogui.keyDown(tecla)
        time.sleep(max(0.0, float(hold_s)))
        pyautogui.keyUp(tecla)
        return True
    except Exception:
        return False

# ------------------ Leitura robusta da FILA ------------------
def _normalize_header(header_cells):
    norm = []
    for h in header_cells:
        h2 = str(h).strip().strip('"').strip().lower()
        if h2.startswith("\ufeff"):
            h2 = h2.lstrip("\ufeff")
        norm.append(h2)
    return norm

def _map_header_to_needed(header_norm):
    idx = {}
    for need in NEEDED_COLS:
        aliases = ALIASES.get(need, {need})
        found = None
        for a in aliases:
            if a in header_norm:
                found = header_norm.index(a)
                break
        if found is None:
            return None
        idx[need] = found
    return idx

def read_queue_rows_any_delim(path, max_rows=200):
    """
    Lê exec_queue.csv aceitando ; ou , e cabeçalhos equivalentes.
    Retorna (rows:list[dict], delimiter:str) ou ([], None).
    """
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            head = f.read(4096)
            if not head:
                return [], None

            try:
                dialect = csv.Sniffer().sniff(head, delimiters=";,")
            except Exception:
                dialect = csv.excel
                dialect.delimiter = ";" if ";" in head else ","
            delim = dialect.delimiter

            f.seek(0)
            rdr = csv.reader(f, dialect)
            header = next(rdr, None)
            if not header:
                return [], None

            header_norm = _normalize_header(header)
            idx_map = _map_header_to_needed(header_norm)
            if not idx_map:
                alt = "," if delim == ";" else ";"
                f.seek(0)
                rdr = csv.reader(f, delimiter=alt)
                header = next(rdr, None)
                if not header:
                    return [], None
                header_norm = _normalize_header(header)
                idx_map = _map_header_to_needed(header_norm)
                if not idx_map:
                    print("[ERRO] Fila com colunas inesperadas; header_detectado=", header_norm)
                    return [], None
                delim = alt

            rows = []
            for i, row in enumerate(rdr):
                if not row or all((str(c).strip()=="" for c in row)):
                    continue
                if i == 0 and len(row) >= len(header_norm):
                    maybe_hdr = _normalize_header(row[:len(header_norm)])
                    if maybe_hdr == header_norm:
                        continue
                try:
                    rec = {k: row[idx_map[k]] if idx_map[k] < len(row) else "" for k in NEEDED_COLS}
                except Exception:
                    continue
                rows.append(rec)
                if len(rows) >= max_rows:
                    break
            return rows, delim

    except FileNotFoundError:
        return [], None
    except Exception as e:
        print("[ERRO] Falha ao ler fila:", repr(e))
        return [], None

def write_queue_df(df: pd.DataFrame, path: str, delimiter: str = ";"):
    try:
        df.to_csv(path, index=False, sep=delimiter, encoding="utf-8")
    except Exception as e:
        print("[ERRO] Gravando fila:", repr(e))

# -------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Executor SuperDOM (fila → F1/F4/F9) com foco robusto")
    ap.add_argument("--window-title", default="SuperDOM")
    ap.add_argument("--coords-file", default=COORDS_FILE)
    ap.add_argument("--tol", type=int, default=4)
    ap.add_argument("--titlebar-offset", default="120,10")
    ap.add_argument("--center-fallback", action="store_true")
    ap.add_argument("--arm-ladder", action="store_true", help="Clica no superdom_focus_point (ou fallback) antes de enviar F1/F4/F9 (evita boleta)")
    ap.add_argument("--arm-clicks", type=int, default=2, help="Quantos cliques no ladder ao armar")
    ap.add_argument("--key-hold-s", type=float, default=0.03, help="Tempo (s) de keyDown antes do keyUp")
    ap.add_argument("--center-offset", default=None)
    ap.add_argument("--post-click-key", default=None)
    ap.add_argument("--pre-esc", action="store_true")
    ap.add_argument("--warmup-sec", type=int, default=1)
    ap.add_argument("--max-stale-sec", type=int, default=30)
    ap.add_argument("--min-gap-same-side", type=float, default=0.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--focus-mode", choices=["auto","gw","click"], default="click")
    ap.add_argument("--focus-retries", type=int, default=8)
    ap.add_argument("--post-focus-sleep", type=float, default=0.03)
    ap.add_argument("--mark-failed-on-focus", action="store_true")
    ap.add_argument("--poll-sleep", type=float, default=0.01, help="Tempo de polling do executor (s)")
    ap.add_argument("--focus-cooldown-s", type=float, default=0.50, help="Intervalo mínimo entre focos completos")

    args = ap.parse_args()

    if os.getenv("EXEC_PYAUTOGUI_PAUSE") is not None:
        try: pyautogui.PAUSE = float(os.getenv("EXEC_PYAUTOGUI_PAUSE"))
        except: pass

    global FOCUS_RETRIES, POST_FOCUS_SLEEP
    FOCUS_RETRIES = max(1, int(args.focus_retries))
    POST_FOCUS_SLEEP = max(0.0, float(args.post_focus_sleep))

    if os.getenv("EXEC_POST_SLEEP_S") is not None:
        try: POST_FOCUS_SLEEP = max(0.0, float(os.getenv("EXEC_POST_SLEEP_S")))
        except: pass

    if os.getenv("EXEC_POLL_SLEEP") is not None:
        try: args.poll_sleep = max(0.005, float(os.getenv("EXEC_POLL_SLEEP")))
        except: pass

    if os.getenv("EXEC_FOCUS_COOLDOWN_S") is not None:
        try: args.focus_cooldown_s = max(0.0, float(os.getenv("EXEC_FOCUS_COOLDOWN_S")))
        except: pass

    try:
        tbx, tby = map(int, str(args.titlebar_offset).split(","))
        titlebar_offset = (tbx, tby)
    except Exception:
        titlebar_offset = (120, 10)

    center_offset = None
    if args.center_offset:
        try:
            cx, cy = map(int, str(args.center_offset).split(","))
            center_offset = (cx, cy)
        except Exception:
            center_offset = None

    try:
        cfg = carregar_coordenadas(args.coords_file)
        sd = carregar_superdom_coords(cfg)
        LEFT, TOP, WIDTH, HEIGHT = int(sd["left"]), int(sd["top"]), int(sd["width"]), int(sd["height"])

        global _FOCUS_POINT
        _FOCUS_POINT = _get_focus_point(cfg)

        post_rect = cfg.get(args.post_click_key) if args.post_click_key else None
        if post_rect:
            for key in ("left","top","width","height"):
                if key not in post_rect:
                    print(f"[WARN] Bloco '{args.post_click_key}' incompleto; ignorando post-click.")
                    post_rect = None
                    break

    except Exception as e:
        print("[ERRO] Coordenadas do SuperDOM:", e)
        print("Crie/ajuste o arquivo JSON:", args.coords_file)
        return

    print("Executor SuperDOM (puro) ativo. Aguardando fila…")
    print(f"- Coords file: {args.coords_file}")
    print(f"- Título: {args.window_title} | pos=({LEFT},{TOP}) w={WIDTH} h={HEIGHT} | tol={args.tol}")
    print(f"- Warmup={args.warmup_sec}s | max-stale={args.max_stale_sec}s | gap_same_side={args.min_gap_same_side}s | dry_run={args.dry_run}")
    print(f"- Focus mode={args.focus_mode} | retries={FOCUS_RETRIES} | post-sleep={POST_FOCUS_SLEEP:.2f}s | focus-cooldown={args.focus_cooldown_s:.2f}s")
    print(f"- Poll-sleep={args.poll_sleep:.3f}s | pyautogui.pause={pyautogui.PAUSE:.2f} | center-fallback={'ON' if args.center_fallback else 'OFF'} | pre-esc={'ON' if args.pre_esc else 'OFF'}")
    if _FOCUS_POINT is not None:
        print(f"- Focus point cadastrado: superdom_focus_point=({_FOCUS_POINT[0]},{_FOCUS_POINT[1]})")
    else:
        print("- Focus point cadastrado: (não encontrado)")
    print(f"- arm-ladder={'ON' if args.arm_ladder or (_FOCUS_POINT is not None) else 'OFF'} | pre-esc={'ON' if args.pre_esc else 'OFF'} | key-hold={args.key_hold_s:.2f}s | arm-clicks={args.arm_clicks}")

    os.makedirs(LOGS_DIR, exist_ok=True)
    start_ts = time.time()
    last_side_sent_ts = {"BUY": 0.0, "SELL": 0.0}
    last_focus_ok_ts = 0.0
    last_side_sent_wall = 0.0  # para grace de FLATTEN

    def try_focus_once(allow_inner_click: bool):
        if args.focus_mode == "click":
            return focar_superdom_click_only(
                LEFT, TOP, WIDTH, HEIGHT,
                titlebar_offset=titlebar_offset,
                allow_inner_click=allow_inner_click,
                center_offset=center_offset,
                arm_clicks=args.arm_clicks
            )
        elif args.focus_mode == "gw":
            return focar_superdom_pygetwindow(
                args.window_title, LEFT, TOP, WIDTH, HEIGHT, args.tol,
                titlebar_offset=titlebar_offset,
                allow_inner_click=allow_inner_click,
                center_offset=center_offset,
                arm_clicks=args.arm_clicks
            )
        else:  # auto
            ok = focar_superdom_pygetwindow(
                args.window_title, LEFT, TOP, WIDTH, HEIGHT, args.tol,
                titlebar_offset=titlebar_offset,
                allow_inner_click=allow_inner_click,
                center_offset=center_offset,
                arm_clicks=args.arm_clicks
            )
            if not ok:
                ok = focar_superdom_click_only(
                    LEFT, TOP, WIDTH, HEIGHT,
                    titlebar_offset=titlebar_offset,
                    allow_inner_click=allow_inner_click,
                    center_offset=center_offset,
                    arm_clicks=args.arm_clicks
                )
            return ok

    queue_delim = ";"  # default; será atualizado pela leitura
    while True:
        try:
            if (time.time() - start_ts) < args.warmup_sec:
                time.sleep(0.1)
                continue

            if not os.path.exists(QUEUE_FILE):
                time.sleep(args.poll_sleep)
                continue

            try:
                if os.path.getsize(QUEUE_FILE) < 10:
                    time.sleep(args.poll_sleep)
                    continue

                rows, delim = read_queue_rows_any_delim(QUEUE_FILE, max_rows=500)
                if not rows:
                    time.sleep(args.poll_sleep)
                    continue

                queue_delim = delim or queue_delim
                df = pd.DataFrame(rows)
                for c in NEEDED_COLS:
                    if c not in df.columns:
                        df[c] = ""

            except Exception as e:
                print("[ERRO] Leitura da fila:", repr(e))
                time.sleep(args.poll_sleep)
                continue

            try:
                if "setup" not in df.columns:
                    df["setup"] = ""
                df["key"] = df["timestamp"].astype(str).str.strip() + "|" + \
                            df["action"].astype(str).str.strip().str.upper() + "|" + \
                            df["setup"].astype(str)
                mask_pending = df["status"].astype(str).str.upper().eq("PENDING")
                dupes = df[mask_pending]["key"].duplicated(keep="first")
                if dupes.any():
                    dup_idx = df[mask_pending].index[dupes]
                    df.loc[dup_idx, "status"] = "SKIPPED_DUP"
            except Exception:
                pass

            altered = False
            for idx, row in df.iterrows():
                status = str(row.get("status","")).upper()
                if status != "PENDING":
                    continue

                action = str(row.get("action","")).upper().strip()
                tecla  = ACTIONS.get(action)
                motivo = str(row.get("motivo","")).strip()
                setup  = str(row.get("setup","")).strip()
                ev     = str(row.get("ev","")).strip()

                ts_cmd = _parse_dt(row.get("timestamp"))
                if _seconds_since(ts_cmd) > args.max_stale_sec:
                    df.at[idx, "status"] = "STALE"
                    altered = True
                    continue

                if action in ("BUY","SELL"):
                    dt_gap = time.time() - last_side_sent_ts.get(action, 0.0)
                    if dt_gap < args.min_gap_same_side:
                        continue

                if action == "FLATTEN" and (time.time() - last_side_sent_wall) < 0.40:
                    # FLATTEN é comando de emergência: não marcar como SKIPPED.
                    # Apenas aguarda um curto intervalo para evitar "amassar" teclas.
                    time.sleep(0.02)

                need_full_focus = (action == "FOCUS") or (action == "FLATTEN") or ((time.time() - last_focus_ok_ts) >= args.focus_cooldown_s)
                ok_focus = True
                if need_full_focus:
                    allow_inner = (action != "FOCUS") and (bool(args.center_fallback) or bool(args.arm_ladder) or (_FOCUS_POINT is not None))
                    ok_focus = False
                    for _ in range(max(1, FOCUS_RETRIES)):
                        ok_focus = try_focus_once(allow_inner_click=allow_inner)
                        if ok_focus:
                            break
                        time.sleep(0.03 if action == "FLATTEN" else 0.10)

                    if not ok_focus:
                        print("[WARN] FOCUS falhou apos %d tentativas." % FOCUS_RETRIES)
                        if args.mark_failed_on_focus:
                            df.at[idx, "status"] = "FAILED_FOCUS"
                            altered = True
                        continue

                    last_focus_ok_ts = time.time()
                    time.sleep(0.02 if action == "FLATTEN" else POST_FOCUS_SLEEP)

                if (action != "FOCUS"):
                    if args.post_click_key and isinstance(post_rect, dict) and "left" in post_rect:
                        click_rect_center(post_rect)
                        time.sleep(0.02)

                if action == "FOCUS":
                    print("Executando: FOCUS (apenas foco)")
                    df.at[idx, "status"] = "DONE"
                    altered = True
                    _write_exec_state(action, "DONE")
                    continue

                if action in ("BUY","SELL","FLATTEN"):
                    if (_FOCUS_POINT is not None) or args.arm_ladder or args.center_fallback:
                        _arm_ladder(LEFT, TOP, WIDTH, HEIGHT, center_offset=center_offset, clicks=args.arm_clicks)
                        time.sleep(0.02)
                    if args.pre_esc:
                        try:
                            pyautogui.press("esc")
                            time.sleep(0.01)
                        except Exception:
                            pass

                if tecla is None:
                    print(f"[SKIP] Acao desconhecida: {action}")
                    df.at[idx, "status"] = "SKIPPED"
                    altered = True
                    continue

                print(_format_exec_message(action, motivo, setup, ev))

                ok = True if args.dry_run else enviar_tecla(tecla, hold_s=args.key_hold_s)

                # -------- PATCH: FLATTEN envia F9 duas vezes --------
                if ok and (not args.dry_run) and (action == "FLATTEN"):
                    try:
                        time.sleep(0.05)
                        enviar_tecla(tecla, hold_s=args.key_hold_s)
                    except Exception:
                        pass
                # -----------------------------------------------

                if ok:
                    df.at[idx, "status"] = "DONE"
                    altered = True
                    if action in ("BUY","SELL"):
                        last_side_sent_ts[action] = time.time()
                        last_side_sent_wall = time.time()
                    _update_position_state_after(action, ok_sent=True)
                    _write_exec_state(action, "DONE")
                else:
                    print("[WARN] Falha ao enviar tecla.")
                    _write_exec_state(action, "FAILED")

            if altered:
                write_queue_df(df, QUEUE_FILE, delimiter=queue_delim)

            time.sleep(args.poll_sleep)

        except KeyboardInterrupt:
            print("\n⏹️ Encerrado pelo usuário.")
            break
        except Exception as e:
            print("[LOOP] Erro:", repr(e))
            time.sleep(args.poll_sleep)

if __name__ == "__main__":
    main()
