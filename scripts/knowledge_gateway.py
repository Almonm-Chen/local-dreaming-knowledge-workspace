"""Dreaming default front door; preserve the HRDEMO compatibility contract."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "knowledge" / "09_Dreaming试点"
CONFIG = ROOT / "runner-data" / "knowledge-runtime" / "dreaming-routing.json"
ENTRY = PILOT / "dreaming_incremental.py"

def enable(root):
    if Path(root).resolve() != ROOT.resolve() or not CONFIG.is_file():
        return False
    try:
        return json.loads(CONFIG.read_text("utf-8"))["default"] == "dreaming"
    except (OSError, ValueError, TypeError, KeyError):
        return False

def select(data):
    if data.get("stage") not in {"task_start", "before_draft", "materials_read"}:
        return None
    text = " ".join(str(data.get(k) or "") for k in ("scenario","taskType","intent")).lower()
    if re.search(r"面试卡|interview[-_ ]card",text): return "interview-card"
    if re.search(r"初面复盘|跨岗位复盘|interview[-_ ]retro",text): return "interview-retro"
    if re.search(r"独立预筛|预筛选|prescreen",text): return "prescreen"
    if re.search(r"岗位口径|jd口径|jd 口径|role[-_ ]scope",text): return "role-scope"
    return None

def subprocess_json(args):
    env=dict(os.environ,PYTHONIOENCODING="utf-8",PYTHONDONTWRITEBYTECODE="1")
    run=subprocess.run(args,cwd=ROOT,env=env,capture_output=True,encoding="utf-8",timeout=20)
    if run.returncode:
        raise RuntimeError("Knowledge process failed")
    return json.loads(run.stdout)

def context(root,data,legacy_context):
    """Resolve Dreaming first; keep accepted facts, evidence and feedback on original contract."""
    new = None
    if enable(root) and (task := select(data)):
        try:
            row = subprocess_json([sys.executable,str(ENTRY),"lookup",task])
            if row["status"] == "available" and row.get("reference_only") is True:
                new = row
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError):
            pass
    result = legacy_context()
    if new:
        result["dreamingReference"] = new
    return result

def scheduled_prepare():
    if not enable(ROOT):
        return {"status":"blocked_not_enabled"}
    native = Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe"
    node = str(native) if native.is_file() else shutil.which("node")
    if not node:
        return {"status":"blocked_calendar_unavailable"}
    try:
        gate = subprocess_json([node,str(ROOT/"scripts"/"knowledge_workday.mjs")])
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return {"status":"blocked_calendar_unavailable"}
    # Only a positive calendar decision can prepare a publication.
    if gate.get("status") != "run":
        return {"status":gate.get("status","blocked_calendar_unavailable"),"date":gate.get("date")}
    batch = subprocess_json([sys.executable,str(ENTRY),"prepare"])
    return {"status":"pending" if batch.get("receipt") else "no_changes", "date":gate["date"], **batch}

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser()
    parser.add_argument("command", choices=["scheduled-prepare","status"])
    a=parser.parse_args()
    result=scheduled_prepare() if a.command=="scheduled-prepare" else {"default":"dreaming" if enable(ROOT) else "legacy"}
    print(json.dumps(result, ensure_ascii=False, indent=2))
