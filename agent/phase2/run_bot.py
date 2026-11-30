# CPU-only runner for the VM (derived from the approved Kaggle CPU deploy cell).
# Loads the bot modules from this folder, starts the Telegram engine bot with no
# render engine (the bot then answers "studio not running" for render requests).
import os, sys, time, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_ROOT = os.environ.get("ZI_OUT_ROOT", "/var/lib/zibot/state")
os.makedirs(OUT_ROOT, exist_ok=True)
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location("zi_bot", os.path.join(HERE, "zi_bot.py"))
zi_bot = importlib.util.module_from_spec(spec)
sys.modules["zi_bot"] = zi_bot
spec.loader.exec_module(zi_bot)
token = os.environ.get("ZI_BOT_TOKEN", "").strip()
if not token:
    sys.exit("ZI_BOT_TOKEN missing")
bot = zi_bot.start_engine_bot(token=token, make_track=None, run_queue=None,
                              out_root=OUT_ROOT, work="/var/lib/zibot/work")
while True:
    time.sleep(60)
