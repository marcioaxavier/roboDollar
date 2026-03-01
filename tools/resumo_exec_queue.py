# tools/resumo_exec_queue.py
import pandas as pd

path = r"C:\Projetos\RoboMiniDolar\logs\exec_queue.csv"
df = pd.read_csv(path, sep=";")

df["timestamp"] = pd.to_datetime(df["timestamp"])
df["day"] = df["timestamp"].dt.date

# Contagem por action/status
print("\n=== CONTAGEM POR DIA / ACTION ===")
print(df.groupby(["day","action"]).size().unstack(fill_value=0))

# Saídas por reason (quando existir)
df["reason"] = df["setup"].astype(str).str.extract(r"REASON=([^|]+)", expand=False)
out = df[df["action"].eq("FLATTEN")].copy()

print("\n=== SAÍDAS (FLATTEN) POR DIA / REASON ===")
print(out.groupby(["day","reason"]).size().unstack(fill_value=0))

# PnL por dia (somente FLATTEN DONE)
out_done = out[out["status"].eq("DONE")].copy()
out_done["pnl"] = pd.to_numeric(out_done["setup"].astype(str).str.extract(r"PNL_T=([-0-9]+)")[0], errors="coerce").fillna(0)

print("\n=== PnL_T SOMA POR DIA (apenas FLATTEN DONE) ===")
print(out_done.groupby("day")["pnl"].sum().sort_index())

# Percentual TIMEOUT
timeout = out_done[out_done["reason"].eq("TIMEOUT")]
if len(out_done):
    print("\n=== % TIMEOUT (FLATTEN DONE) ===")
    print((timeout.groupby("day").size() / out_done.groupby("day").size()).fillna(0).sort_index())
