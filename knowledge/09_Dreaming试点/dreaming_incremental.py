"""Local, opt-in incremental Dreaming. No network or model calls."""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from dreaming import PILOT, ROOT, read_json, write_json

ENTRY = PILOT / "Dreaming试点入口.md"
CONFIG = PILOT / "sources.json"
RELEASES = PILOT / "releases"
NAMES = {"prescreen": "预筛与初面分工", "hr-match": "HR匹配判断", "role-scope": "岗位口径管理"}
TASKS = {"prescreen": "prescreen", "interview-card": "hr-match",
         "interview-retro": "hr-match", "role-scope": "role-scope"}
ROUTES = {
    "prescreen-method": ["prescreen", "hr-match", "role-scope"],
    "spoken-card": ["prescreen", "hr-match", "role-scope"],
    "single-event": ["hr-match"],
    "handoff-method": ["hr-match"],
}
KEY = re.compile(r"[a-zA-Z0-9_-]{1,100}")
VERSION = re.compile(r"\d{8}T\d{6}Z-[a-f0-9]{6}")
LEGACY_VERSION = "20261209T011413Z-f5c57e"

def current():
    line = re.search(r"^版本：([^\r\n]+)", ENTRY.read_text("utf-8"), re.M)
    if not line or not VERSION.fullmatch(line[1]):
        raise ValueError("无法读取当前发布")
    path = RELEASES / line[1]
    data = read_json(path / "release.json")
    if data["release"] != line[1]:
        raise ValueError("发布清单与入口不一致")
    if "items" not in data:
        if line[1] != LEGACY_VERSION:
            raise ValueError("旧版迁移仅支持已知的首批快照")
        data["items"] = {row["id"]: row for row in read_json(PILOT / "first-proposal.json")["topics"]}
        data["sources"] = {k: dict(v, topics=sorted(ROUTES[k])) for k, v in data["sources"].items()}
        data["legacy"] = True
    return path, data

def identify(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError("来源/会话标识格式不支持")
    return value

def topics(value):
    if not isinstance(value, list) or not value or not set(value) <= set(NAMES):
        raise ValueError("须填写试点主题 ID")
    return sorted(set(value))

def conversation_record(p):
    obj = read_json(p)
    expected = {"session_id", "revision", "status", "scope", "reference", "topics", "summary"}
    if set(obj) != expected or obj["status"] != "completed" or obj["scope"] != "method-only":
        raise ValueError("只接指定已结束会话的招聘方法摘要；不接完整对话。")
    identify(obj["session_id"])
    identify(obj["revision"])
    topics(obj["topics"])
    url = urlparse(obj["reference"])
    if not (url.scheme in {"codex", "thread"} and url.netloc == "threads" or
            url.scheme == "https" and url.netloc == "chatgpt.com" or
            url.scheme == "thread" and url.netloc == obj["session_id"]):
        raise ValueError("需提供 Codex 或 ChatGPT 的原对话引用。")
    if not isinstance(obj["summary"], str) or not 1 <= len(obj["summary"].strip()) <= 1400:
        raise ValueError("需提供不超过 1400 字的脱敏方法摘要。")
    for label in ("逐字稿", "身份证号", "candidate_id"):
        if label in obj["summary"]:
            raise ValueError("不要导入候选人原始记录。")
    return obj

def intake(file):
    obj = conversation_record(file)
    folder = PILOT / "conversation-inputs"
    folder.mkdir(exist_ok=True)
    path = folder / (obj["session_id"] + ".json")
    if path.exists():
        old = conversation_record(path)
        if old == obj:
            print("already imported")
            return
        if old["revision"] == obj["revision"]:
            raise ValueError("相同会话版本内容不一致")
    tmp = folder / (uuid4().hex + ".tmp")
    write_json(tmp, obj)
    os.replace(tmp, path)
    print("conversation queued: " + obj["session_id"])

def snapshot(only=None):
    rows = {}
    root = ROOT.resolve()
    for item in read_json(CONFIG)["sources"]:
        sid = identify(item["id"])
        if only is not None and sid not in only:
            continue
        path = (root / item["path"]).resolve()
        if not any(path.is_relative_to(root / p) for p in ("templates", "knowledge/02_工作方法")) or path.suffix.lower() != ".md":
            raise ValueError("来源超出已约定的文档范围：" + sid)
        if sid in rows or sid.startswith("conversation-"):
            raise ValueError("来源 ID 重复或保留：" + sid)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            continue
        rows[sid] = {**item, "topics": topics(item.get("topics", ROUTES.get(sid))), "sha256": hashlib.sha256(data).hexdigest()}
    for file in sorted((PILOT / "conversation-inputs").glob("*.json")):
        if only is not None and ("conversation-" + file.stem) not in only:
            continue
        obj = conversation_record(file)
        sid = "conversation-" + obj["session_id"]
        if sid in rows or file.stem != obj["session_id"] or file.is_symlink():
            raise ValueError("会话来源与文件绑定不一致")
        rows[sid] = {"id": sid, "path": file.relative_to(ROOT).as_posix(), "label": "指定会话的方法摘要",
                     "kind": "脱敏会话摘要、非正式规则", "ref": obj["reference"],
                     "topics": topics(obj["topics"]), "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}
    return rows

def plan():
    _, old = current()
    new = snapshot()
    previous = old["sources"]
    changed = {k: ("added" if k not in previous else "withdrawn" if k not in new else "changed")
               for k in sorted(set(previous) | set(new)) if previous.get(k) != new.get(k)}
    affected = {t for k in changed for row in (previous.get(k), new.get(k)) if row for t in row["topics"]}
    affected.update(k for k, item in old["items"].items()
                    if any(s in changed for entry in item["entries"] for s in entry["source_ids"]))
    return {"base": old["release"], "changes": changed, "affected": sorted(affected), "sources": new}

def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))

def prepare():
    batch = plan()
    if not batch["affected"]:
        emit({"changes": {}, "affected": [], "receipt": None})
        return
    name = PILOT / "batches" / (uuid4().hex[:12] + ".json")
    name.parent.mkdir(exist_ok=True)
    write_json(name, batch)
    emit({"changes": batch["changes"], "affected": batch["affected"],
          "receipt": name.relative_to(PILOT).as_posix(),
          "inputs": {t: [s for s in batch["sources"].values() if t in s["topics"]] for t in batch["affected"]}})

def render(topic, sources):
    lines = [f"# {NAMES[topic['id']]}", "", "> 派生经验，仅供参考；不覆盖现行规则或岗位口径。", ""]
    if not topic["entries"]:
        lines += ["现有来源不足，本主题暂停复用。", ""]
    for e in topic["entries"]:
        lines += [f"## {e['title']}", "", e["summary"], "", "适用范围：" + e["scope"], "", "来源："]
        for sid in e["source_ids"]:
            row = sources[sid]
            url = (ROOT / row["path"]).as_uri()
            lines.append(f"- [{row['label']}]({url})（{row['kind']}，{row['sha256'][:12]}）")
        lines.append("")
    return "\n".join(lines)

def publish(receipt, proposal):
    lock = PILOT / "publish.lock"
    f = lock.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous_path, old = current()
        batch = read_json(receipt)
        if batch != plan() or not batch["affected"]:
            raise ValueError("来源或发布已变化，或没有增量；请重新生成计划。")
        rows = read_json(proposal)["topics"]
        if sorted(t["id"] for t in rows) != batch["affected"]:
            raise ValueError("提案只应包含本批全部受影响主题。")
        for t in rows:
            if not isinstance(t["entries"], list):
                raise ValueError("主题 entries 须为数组，可因来源不足而留空。")
            for e in t["entries"]:
                for field in ("title", "summary", "scope"):
                    if not isinstance(e[field], str) or not e[field].strip():
                        raise ValueError("字段不能为空：" + field)
                if not e["source_ids"] or not all(s in batch["sources"] and t["id"] in batch["sources"][s]["topics"]
                                                  for s in e["source_ids"]):
                    raise ValueError("不能使用已撤回或不属于该主题的来源。")
        items = dict(old["items"])
        items.update({t["id"]: t for t in rows})
        version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:6]
        stage = RELEASES / (".staging-" + version)
        stage.mkdir()
        for t, title in NAMES.items():
            name = title + ".md"
            if t in batch["affected"]:
                (stage / name).write_text(render(items[t], batch["sources"]), encoding="utf-8")
            else:
                shutil.copyfile(previous_path / name, stage / name)
        write_json(stage / "release.json", {"release": version, "previous": old["release"], "sources": batch["sources"],
                                           "topics": list(NAMES.values()), "items": items, "changes": batch["changes"],
                                           "regenerated": batch["affected"]})
        stage.rename(RELEASES / version)
        index = ["# Dreaming 试点 · 当前版本", "", "版本：" + version, "",
                 "仅为派生经验，不是正式招聘规则。", ""]
        index += [f"- [[09_Dreaming试点/releases/{version}/{name}|{name}]]" for name in NAMES.values()]
        temp = PILOT / (".current-" + version + ".tmp")
        temp.write_text("\n".join(index) + "\n", encoding="utf-8")
        if batch != plan():
            temp.unlink()
            raise ValueError("发布前来源已改变，请重新生成计划；入口保持不变。")
        os.replace(temp, ENTRY)
        emit({"release": version, "regenerated": batch["affected"], "unchanged": sorted(set(NAMES) - set(batch["affected"]))})
    finally:
        f.close()

def lookup(task):
    topic = TASKS[task]
    directory, data = current()
    # Never expose an active conclusion derived from a now-withdrawn or changed source.

    entries = data["items"][topic]["entries"]
    used = {s for e in entries for s in e["source_ids"]}
    active = snapshot(used)
    if any(active.get(s) != data["sources"].get(s) for s in used):
        emit({"status": "source_changed", "task": task, "reference_only": True})
    else:
        emit({"status": "available" if entries else "empty", "task": task, "reference_only": True,
              "release": data["release"], "topic": NAMES[topic],
              "content": (directory / (NAMES[topic] + ".md")).read_text("utf-8") if entries else ""})

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cli = argparse.ArgumentParser(description=__doc__)
    ops = cli.add_subparsers(dest="op", required=True)
    ops.add_parser("plan")
    ops.add_parser("prepare")
    c = ops.add_parser("publish")
    c.add_argument("receipt", type=Path)
    c.add_argument("proposal", type=Path)
    c = ops.add_parser("import-conversation")
    c.add_argument("summary", type=Path)
    ops.add_parser("lookup").add_argument("task", choices=TASKS)
    a = cli.parse_args()
    if a.op == "plan":
        p = plan()
        emit({k: v for k, v in p.items() if k != "sources"})
    elif a.op == "prepare":
        prepare()
    elif a.op == "publish":
        publish(a.receipt, a.proposal)
    elif a.op == "import-conversation":
        intake(a.summary)
    else:
        lookup(a.task)

if __name__ == "__main__":
    main()
