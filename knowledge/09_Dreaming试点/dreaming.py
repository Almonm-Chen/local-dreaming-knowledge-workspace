import argparse
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4

PILOT = Path(__file__).resolve().parent
ROOT = PILOT.parent.parent
MANIFEST = PILOT / "sources.json"

def read_json(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

def write_json(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def source_snapshot():
    result = {}
    for src in read_json(MANIFEST)["sources"]:
        p = (ROOT / src["path"]).resolve(strict=True)
        prefixes = (ROOT / "templates", ROOT / "knowledge" / "02_工作方法")
        if not any(p.is_relative_to(x) for x in prefixes) or p.suffix != ".md":
            raise ValueError("来源不在试点范围：" + src["id"])
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        result[src["id"]] = {**src, "sha256": digest}
    return result

def prepare():
    receipts = PILOT / "batches"
    receipts.mkdir(exist_ok=True)
    sources = source_snapshot()
    path = receipts / (uuid4().hex[:12] + ".json")
    write_json(path, {"sources": sources})
    print(path.relative_to(PILOT).as_posix())

def publish(receipt_path, proposal_path):
    pointer = PILOT / "Dreaming试点入口.md"
    if pointer.exists():
        raise ValueError("Existing release detected. Use dreaming_incremental.py for updates.")
    sources = read_json(receipt_path)["sources"]
    if sources != source_snapshot():
        raise ValueError("输入版本已变更，请重新 prepare 和提炼；当前发布不变。")
    items = read_json(proposal_path)["topics"]
    names = {
        "prescreen": "预筛与初面分工",
        "hr-match": "HR匹配判断",
        "role-scope": "岗位口径管理",
    }
    if sorted(item["id"] for item in items) != sorted(names):
        raise ValueError("本版需包含三个试点主题，且不得重复。")
    for topic in items:
        if not topic["entries"]:
            raise ValueError("主题不能为空：" + topic["id"])
        for entry in topic["entries"]:
            if not entry["source_ids"] or not all(sid in sources for sid in entry["source_ids"]):
                raise ValueError("每条经验须关联本批来源。")
    release = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:6]
    out = PILOT / "releases"
    out.mkdir(exist_ok=True)
    stage = out / (".staging-" + release)
    stage.mkdir()
    labels = []
    for topic in items:
        name = names[topic["id"]]
        labels.append(name)
        lines = [f"# {name}", "", "> 派生经验，仅供参考；不覆盖现行规则或已批准岗位口径。", ""]
        for entry in topic["entries"]:
            lines += [f"## {entry['title']}", "", entry["summary"], "", "适用范围：" + entry["scope"], "", "来源："]
            for sid in entry["source_ids"]:
                src = sources[sid]
                url = (ROOT / src["path"]).as_uri()
                lines.append(f"- [{src['label']}]({url})（{src['kind']}，版本指纹 {src['sha256'][:12]}）")
            lines.append("")
        (stage / (name + ".md")).write_text("\n".join(lines), encoding="utf-8")
    write_json(stage / "release.json", {"release": release, "sources": sources, "topics": labels})
    stage.rename(out / release)
    contents = ["# Dreaming 试点 · 当前版本", "", "版本：" + release, "", "仅为派生经验，不是正式招聘规则。", ""]
    contents += [f"- [[09_Dreaming试点/releases/{release}/{name}|{name}]]" for name in labels]
    pointer = PILOT / (".current-" + release + ".tmp")
    pointer.write_text("\n".join(contents) + "\n", encoding="utf-8")
    os.replace(pointer, PILOT / "Dreaming试点入口.md")
    print((out / release).relative_to(PILOT).as_posix())

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Dreaming 文档试点：记录输入版本，发布完整派生版本。")
    ops = parser.add_subparsers(dest="operation", required=True)
    ops.add_parser("prepare")
    publish_parser = ops.add_parser("publish")
    publish_parser.add_argument("receipt", type=Path)
    publish_parser.add_argument("proposal", type=Path)
    args = parser.parse_args()
    if args.operation == "prepare":
        prepare()
    else:
        publish(args.receipt, args.proposal)
