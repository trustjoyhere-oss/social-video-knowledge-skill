#!/usr/bin/env python3
"""Portable, explicit-workspace video knowledge pipeline. Core is stdlib only."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime
import hashlib
import importlib.util
from importlib import import_module
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit, quote

sys.dont_write_bytecode = True
VERSION = "1.1.0"
PACKAGE = next((p for p in (Path(__file__).resolve().parent.parent, Path(sys.prefix).resolve().parent)
                if (p / "SKILL.md").is_file()), Path(__file__).resolve().parent)
MAX_TEXT = 2_000_000
CARD_TEMPLATE = {
    "summary": "", "topics": [], "key_points": [], "audience": "未明确",
    "prerequisites": "未确认", "sop": [], "actions": [], "evidence": [],
    "material_scope": "", "limitations": [], "verification_status": "未核验",
    "verification": [], "related_notes": [], "review_suggestion": "保留参考",
}


class SkillError(Exception):
    pass


def media_adapter():
    return import_module(".media_sources", __package__) if __package__ else import_module("media_sources")


def index_module():
    return import_module(".knowledge_index", __package__) if __package__ else import_module("knowledge_index")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".svk-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def save_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def workspace_at(raw, create=False):
    if not raw:
        raise SkillError("必须用 --workspace 指定用户选择的知识库目录。")
    supplied = Path(raw).expanduser()
    if not supplied.is_absolute():
        raise SkillError("--workspace 必须是绝对路径，避免定时任务写到意外位置。")
    root = supplied.resolve()
    if root == Path(root.anchor) or root == Path.home().resolve():
        raise SkillError("请选择专用子文件夹，不要使用磁盘根目录或整个用户目录。")
    if root == PACKAGE or PACKAGE in root.parents:
        raise SkillError("知识库必须放在技能包目录以外，避免升级技能时丢失数据。")
    marker = root / "video-knowledge.json"
    if not create and not marker.is_file():
        raise SkillError("该目录尚未初始化，请先执行 init。")
    if marker.exists() and read_json(marker).get("schema_version") != 1:
        raise SkillError("知识库版本不匹配；未修改原文件。")
    # Refuse symlink/junction children that could redirect ordinary writes.
    for name in ("records", "notes", "daily", "private", "收藏", "喜欢", "日报", "模板", "系统"):
        child = root / name
        if child.exists() and (child.resolve() != child or not child.is_dir()):
            raise SkillError(f"目录 {name} 不是普通子目录，请选择独立知识库目录。")
    if create:
        root.mkdir(parents=True, exist_ok=True)
        if not marker.exists() and any((root / n).exists() for n in ("records", "notes", "daily", "private")):
            raise SkillError("目录含同名子目录但没有本技能标记，请选择空的专用子文件夹。")
        for name in ("records", "private", "收藏", "喜欢", "日报", "模板", "系统"):
            (root / name).mkdir(exist_ok=True)
        for name in ("收藏笔记.md", "喜欢笔记.md", "日报.md"):
            target = root / "模板" / name
            if not target.exists():
                atomic_text(target, (PACKAGE / "templates" / name).read_text(encoding="utf-8"))
        if not marker.exists():
            save_json(marker, {"schema_version": 1, "skill_version": VERSION, "created_at": now()})
    return root


@contextmanager
def workspace_lock(root):
    lock = root / "private" / "operation.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise SkillError("已有任务运行或遗留 operation.lock。确认无任务在运行后，手动移除该锁再重试。")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"pid": os.getpid(), "started_at": now()}))
        yield
    finally:
        lock.unlink(missing_ok=True)


def clean_url(raw):
    raw = raw.strip()
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise SkillError("请输入不含账号密码的 http/https 视频链接。")
    host = parts.hostname.lower()
    if host.endswith("douyin.com") and (host == "douyin.com" or host.endswith(".douyin.com")):
        match = re.search(r"/video/(\d+)", parts.path)
        query = dict(parse_qsl(parts.query))
        dy_id = match.group(1) if match else query.get("modal_id", "")
        if dy_id.isdigit():
            return "https://www.douyin.com/video/" + dy_id
    ignored = {"fbclid", "gclid", "share_app_id", "share_link_id", "si", "feature"}
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k not in ignored]
    netloc = host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", urlencode(sorted(query)), ""))


def record_id(source):
    match = re.fullmatch(r"https://www\.douyin\.com/video/(\d+)", source)
    if match:
        return "dy-" + match.group(1)
    return "v-" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]


def record_path(root, item_id):
    if not re.fullmatch(r"(?:dy-\d+|v-[a-f0-9]{24})", item_id):
        raise SkillError("无效的条目 ID。请使用 pending 返回的 ID。")
    return root / "records" / (item_id + ".json")


def load_record(root, item_id):
    path = record_path(root, item_id)
    if not path.is_file():
        raise SkillError("条目不存在。")
    return read_json(path)


def records(root):
    return [read_json(p) for p in sorted((root / "records").glob("*.json"))]


def parse_transcript(path):
    if path.stat().st_size > 10_000_000:
        raise SkillError("文本超过 10 MB，请先分段。")
    raw = path.read_text(encoding="utf-8-sig").strip()
    if path.suffix.lower() not in (".srt", ".vtt"):
        return raw, []
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    segments = []
    timing = re.compile(r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})")
    def seconds(groups):
        h, m, s, ms = groups
        return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
    for block in re.split(r"\n\s*\n", raw):
        lines = block.splitlines()
        for index, line in enumerate(lines):
            if "-->" not in line:
                continue
            times = timing.findall(line)
            if len(times) != 2:
                continue
            text = re.sub(r"<[^>]+>", "", " ".join(lines[index + 1:])).strip()
            if text:
                segments.append({"start": seconds(times[0]), "end": seconds(times[1]), "text": text})
            break
    if not segments:
        raise SkillError("字幕文件没有可识别的时间轴/正文；请检查格式或改为纯文本。")
    return "\n".join(s["text"] for s in segments), segments


def source_identity(source, override=None):
    if override:
        return clean_url(override)
    if source.startswith(("https://", "http://")):
        return clean_url(source)
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise SkillError("本地输入文件不存在。")
    # Content identity avoids collisions when two files have the same basename.
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return "local-sha256:" + digest.hexdigest()


def ingest(root, source, title=None, author=None, source_url=None, model="small", language="zh", media_url=None,
           source_type="manual", description=""):
    identity = source_identity(source, source_url)
    item_id = record_id(identity)
    path = record_path(root, item_id)
    if path.exists():
        old = read_json(path)
        return {"id": item_id, "status": "skipped", "existing_status": old["status"]}
    existing = index_module().lookup(root, identity)
    if existing:
        return {"id": item_id, "status": "skipped", "existing_status": "indexed_note",
                "note": existing["path"], "source_type_differs": existing.get("source") != source_type}
    local = None if source.startswith(("http://", "https://")) else Path(source).expanduser().resolve()
    if local and local.suffix.lower() in (".txt", ".md", ".srt", ".vtt"):
        text, segments = parse_transcript(local)
        result = {"title": local.stem, "transcript": text, "segments": segments,
                  "transcription_method": "user_supplied_text"}
    else:
        result = media_adapter().transcribe_source(source, root, model=model, language=language or None, media_url=media_url)
    transcript = result.get("transcript", "").strip()
    if not transcript:
        raise SkillError("没有取得真实转写，未生成知识卡。可导入本地音视频或人工校对的字幕。")
    if len(transcript) > MAX_TEXT:
        raise SkillError("转写过长，请拆成多段导入；没有截断保存。")
    returned_source = result.get("source")
    if returned_source and not source_url and returned_source.startswith(("http://", "https://")):
        identity = clean_url(returned_source)
        item_id = record_id(identity)
        path = record_path(root, item_id)
        if path.exists():
            old = read_json(path)
            return {"id": item_id, "status": "skipped", "existing_status": old["status"]}
        existing = index_module().lookup(root, identity)
        if existing:
            return {"id": item_id, "status": "skipped", "existing_status": "indexed_note", "note": existing["path"]}
    record = {"id": item_id, "source": identity, "title": (title or result.get("title") or "未命名视频").strip(),
              "author": author or result.get("author") or "", "status": "pending", "source_type": source_type,
              "description": description or result.get("description") or "",
              "created_at": now(), "transcription_method": result.get("transcription_method", "unknown"),
              "transcript": transcript, "segments": result.get("segments", [])}
    save_json(path, record)
    return {"id": item_id, "status": "pending", "record": str(path)}


def compact(text):
    return re.sub(r"\s+", "", text)


def validate_card(card, record, root=None):
    if not isinstance(card, dict) or set(card) != set(CARD_TEMPLATE):
        raise SkillError("知识卡字段不符合模板；参考 templates/card-template.json。")
    for key in ("summary", "audience", "prerequisites", "material_scope"):
        if not isinstance(card[key], str) or not card[key].strip():
            raise SkillError(f"{key} 必须是非空文本。")
    for key in ("topics", "key_points", "actions", "limitations", "related_notes"):
        if not isinstance(card[key], list) or any(not isinstance(v, str) or not v.strip() for v in card[key]):
            raise SkillError(f"{key} 必须是非空字符串构成的列表，可以为空列表。")
    if len(card["topics"]) > 3:
        raise SkillError("标签最多 3 个，优先复用现有分类。")
    if record.get("source_type") == "like" and len(card["key_points"]) > 3:
        raise SkillError("喜欢卡保持轻量，最多 3 个看点。")
    if card["review_suggestion"] not in ("保留参考", "深入整理", "暂不处理"):
        raise SkillError("处理建议只能是 保留参考、深入整理 或 暂不处理，不改变真实整理状态。")
    if card["verification_status"] not in ("未核验", "部分核验", "已核验") or not isinstance(card["verification"], list):
        raise SkillError("核验状态或核验记录格式无效。")
    if card["verification_status"] != "未核验" and not card["verification"]:
        raise SkillError("没有核验依据，不能升级核验状态。")
    for entry in card["verification"]:
        if (not isinstance(entry, dict) or set(entry) != {"claim", "source", "conclusion", "date"}
                or any(not isinstance(v, str) or not v.strip() for v in entry.values())):
            raise SkillError("核验记录须包含 claim/source/conclusion/date 非空文本。")
        checked_source = clean_url(entry["source"])
        if checked_source == record["source"]:
            raise SkillError("原视频仅证明说过什么，不能单独作为外部核验依据。")
        try:
            date.fromisoformat(entry["date"])
        except ValueError:
            raise SkillError("核验日期须为 YYYY-MM-DD。") from None
    for relative in card["related_notes"]:
        if root is None or not index_module().safe_relative(root, relative).is_file():
            raise SkillError("相关笔记必须是实际存在的知识库内相对路径。")
    if not isinstance(card["sop"], list):
        raise SkillError("sop 必须是列表。")
    for step in card["sop"]:
        if (not isinstance(step, dict) or set(step) != {"step", "detail", "basis"}
            or any(not isinstance(step[k], str) or not step[k].strip() for k in ("step", "detail"))
            or step["basis"] not in ("source", "suggestion")):
            raise SkillError("SOP 每步必须有 step、detail 和 basis(source/suggestion)。")
    if not isinstance(card["evidence"], list):
        raise SkillError("evidence 必须是列表。")
    transcript = compact(record["transcript"])
    for evidence in card["evidence"]:
        if not isinstance(evidence, dict) or set(evidence) != {"quote", "timestamp"}:
            raise SkillError("evidence 每项必须有 quote 和 timestamp。")
        quote = evidence["quote"]
        if not isinstance(quote, str) or not compact(quote) or compact(quote) not in transcript:
            raise SkillError("引文不在真实转写中，未保存知识卡。")
        timestamp = evidence["timestamp"]
        if timestamp is not None:
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or timestamp < 0:
                raise SkillError("timestamp 只能是非负秒数或 null。")
            found = any(compact(quote) in compact(s["text"]) and abs(s["start"] - timestamp) <= 1.0
                        for s in record.get("segments", []))
            if not found:
                raise SkillError("引文时间戳没有对应原始转写片段；请使用真实片段起点或 null。")
    return card


def md_inline(text):
    text = " ".join(str(text).splitlines())
    return re.sub(r"([\\`*{}\[\]<>!|#])", r"\\\1", text)


def bullet_block(values, empty="无 / 未提供"):
    return "\n".join("- " + md_inline(v) for v in values) if values else empty


def render_template(filename, fields):
    text = (PACKAGE / "templates" / filename).read_text(encoding="utf-8")
    required = set(re.findall(r"\{\{([a-z_]+)\}\}", text))
    if required - set(fields):
        raise SkillError("模板含未知占位符，请检查包内 templates；没有写入笔记。")
    return re.sub(r"\{\{([a-z_]+)\}\}", lambda match: str(fields[match.group(1)]), text)


def quote_lines(text):
    return "\n".join("> " + md_inline(line) if line else ">" for line in (text or "尚未提供。").splitlines())


def render_note(record, card, completed_at):
    kind = record.get("source_type", "manual")
    fm = {"条目ID": record["id"], "来源类型": {"collection": "收藏", "like": "喜欢", "manual": "手动导入"}[kind],
          "作者": record["author"], "原视频": record["source"] if record["source"].startswith(("http://", "https://")) else "",
          "标签": card["topics"], "转录状态": "success", "沉淀时间": record["created_at"],
          "整理完成时间": completed_at, "处理状态": "已整理", "核验状态": card["verification_status"]}
    front = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fm.items())
    sop = "\n".join(f"{i}. [{('原文步骤' if step['basis'] == 'source' else '整理者建议')}] {md_inline(step['step'])}：{md_inline(step['detail'])}"
                    for i, step in enumerate(card["sop"], 1)) or "原材料没有可提炼的操作步骤。"
    quotes = [f"{('无时间轴' if item['timestamp'] is None else format(item['timestamp'], 'g') + ' 秒')}｜{item['quote']}"
              for item in card["evidence"]]
    verification = "\n".join("| " + " | ".join(md_inline(item[key]) for key in ("claim", "source", "conclusion", "date")) + " |"
                              for item in card["verification"]) or "| 未提供外部核验 | — | 未核验；原视频只作原文依据 | — |"
    related = "\n".join(f"- [{md_inline(Path(path).stem)}](../{quote(path.replace(chr(92), '/'), safe='/')})"
                        for path in card["related_notes"]) or "无已确认的关联笔记。"
    fields = {"frontmatter": front, "title": md_inline(record["title"]), "summary": md_inline(card["summary"]),
              "material_scope": md_inline(card["material_scope"]), "key_points": bullet_block(card["key_points"]),
              "audience": md_inline(card["audience"]), "prerequisites": md_inline(card["prerequisites"]),
              "sop": sop, "actions": bullet_block(card["actions"]), "evidence": bullet_block(quotes),
              "limitations": bullet_block(card["limitations"]), "verification_rows": verification,
              "related_notes": related, "description_quote": quote_lines(record.get("description", "")),
              "transcript_quote": quote_lines(record["transcript"]), "review_suggestion": card["review_suggestion"]}
    return render_template("喜欢笔记.md" if kind == "like" else "收藏笔记.md", fields)


def note_relative(record):
    if record.get("note_path"):
        return record["note_path"]
    folder = "喜欢" if record.get("source_type") == "like" else "收藏"
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", record["title"]).strip(" .")[:48] or "未命名视频"
    return f"{folder}/{record['created_at'][:10]}-{title}-{record['id'][-8:]}.md"


def existing_note_relative(root, record):
    indexed = index_module().lookup(root, record["source"])
    if indexed:
        return indexed["path"]
    relative = note_relative(record)
    if index_module().safe_relative(root, relative).is_file():
        return relative
    legacy = "notes/" + record["id"] + ".md"
    if index_module().safe_relative(root, legacy).is_file():
        return legacy
    raise SkillError("已完成条目的笔记缺失；先 reindex 预览或从备份恢复，不会静默重建覆盖。")


def commit(root, item_id, card):
    record = load_record(root, item_id)
    relative = note_relative(record)
    target = index_module().safe_relative(root, relative)
    if record["status"] == "completed":
        relative = existing_note_relative(root, record)
        target = index_module().safe_relative(root, relative)
        if not index_module().lookup(root, record["source"]):
            index_module().register(root, record, relative, record.get("card", {}).get("topics", []))
        index_module().refresh_knowledge_index(root)
        return {"id": item_id, "status": "skipped", "note": str(target)}
    validate_card(card, record, root)
    existing = index_module().lookup(root, record["source"])
    if existing:
        raise SkillError("该视频已有索引笔记，请先检查原笔记；不创建第二张卡或覆盖个人备注。")
    if target.exists():
        raise SkillError("同名笔记已存在，未覆盖。请检查是否是上次任务中断遗留文件，并备份后处理。")
    completed_at = now()
    atomic_text(target, render_note(record, card, completed_at))
    record.update(status="completed", completed_at=completed_at, card=card, note_path=relative)
    save_json(record_path(root, item_id), record)
    index_module().register(root, record, relative, card["topics"])
    index_module().refresh_knowledge_index(root)
    return {"id": item_id, "status": "completed", "note": str(target)}


def report(root, day):
    try:
        day = date.fromisoformat(day).isoformat()
    except ValueError:
        raise SkillError("日期必须为 YYYY-MM-DD。")
    items = records(root)
    done = [r for r in items if r["status"] == "completed" and r.get("completed_at", "").startswith(day)]
    pending = sum(r["status"] == "pending" for r in items)
    paths = []
    for kind in sorted({r.get("source_type", "manual") for r in done} or {"collection"}):
        subset = [r for r in done if r.get("source_type", "manual") == kind]
        label = {"collection": "收藏", "like": "喜欢", "manual": "导入"}[kind]
        groups, counts = {}, {}
        for record in subset:
            tags = record["card"].get("topics", [])
            for tag in tags or ["待分类"]:
                counts[tag] = counts.get(tag, 0) + 1
            groups.setdefault(tags[0] if tags else "待分类", []).append(record)
        lines = []
        for tag, group in sorted(groups.items()):
            lines.extend([f"## {md_inline(tag)}", ""])
            for record in group:
                relative = existing_note_relative(root, record)
                lines.extend([f"### [{md_inline(record['title'])}](../{quote(relative, safe='/')})", "",
                              md_inline(record["card"]["summary"]), "", "行动建议（非本人承诺）：", "",
                              bullet_block(record["card"].get("actions", [])), ""])
        fields = {"date": day, "source_type": kind, "label": label, "new_count": len(subset),
                  "pending_count": pending, "topic_stats": bullet_block([f"{tag} × {count}" for tag, count in sorted(counts.items())]),
                  "items": "\n".join(lines) or "当天没有本技能已完成的知识卡。"}
        relative = f"日报/{day}-{label}日报.md"
        index_module()._write_with_backup(root, relative, render_template("日报.md", fields))
        paths.append(str(root / relative))
    index_module().refresh_report_index(root)
    index_module().refresh_knowledge_index(root)
    return {"report": paths[0], "reports": paths, "completed_today": len(done), "pending_total": pending}


def run_sync(root, args):
    result = media_adapter().collect_favorites(root, limit=args.scan_limit, headless=not args.show_browser)
    outcomes, attempted, skipped = [], 0, 0
    for item in result["items"]:
        identity = clean_url(item["source"])
        if record_path(root, record_id(identity)).exists() or index_module().lookup(root, identity):
            skipped += 1
            continue
        if attempted >= args.limit:
            break
        attempted += 1
        try:
            outcomes.append(ingest(root, identity, title=item.get("title"), author=item.get("author"),
                                   model=args.asr_model, language=args.language, media_url=item.get("media_url"),
                                   source_type="collection", description=item.get("description", "")))
        except Exception as error:
            outcomes.append({"source": identity, "status": "failed", "error": safe_error(error)})
    return {"items": outcomes, "scanned": result.get("scanned", len(result["items"])), "skipped_existing": skipped,
            "skipped_non_video": result.get("skipped_non_video", 0),
            "scan_has_more": result.get("has_more", False),
            "note": "只扫描本次返回的收藏范围；limit 限制新增尝试数，不代表完整历史回填。"}


def safe_error(error):
    if isinstance(error, SkillError):
        return str(error)
    # Adapter errors are deliberately sanitized at source. Unexpected stack traces may contain credentials.
    if type(error).__name__ in ("MediaError", "KnowledgeError"):
        return str(error)
    return f"{type(error).__name__}：操作失败。检查依赖、文件权限和输入格式；未输出可能含凭据的底层日志。"


def positive(value):
    number = int(value)
    if not 1 <= number <= 1000:
        raise argparse.ArgumentTypeError("范围必须是 1 至 1000。")
    return number


def make_parser():
    parser = argparse.ArgumentParser(description="社交视频 → 转写 → 知识卡 → Markdown 日报")
    parser.add_argument("--workspace", help="用户选择的知识库绝对路径（不放在技能目录内）")
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="初始化知识库")
    sub.add_parser("doctor", help="只读检查运行环境，不下载或安装")
    sub.add_parser("login", help="在独立浏览器窗口登录自己的抖音账号")
    p = sub.add_parser("ingest", help="导入一个 URL 或本地音视频/字幕/转写文件")
    p.add_argument("source")
    p.add_argument("--title")
    p.add_argument("--author")
    p.add_argument("--source-url", help="给本地字幕补原视频链接，便于和收藏去重")
    p.add_argument("--source-type", choices=("collection", "like", "manual"), default="manual", help="真实来源行为；默认手动导入，不推断收藏/点赞")
    p.add_argument("--description-file", help="可选：用户提供的真实原始描述 UTF-8 文件，与转写分开保存")
    p.add_argument("--asr-model", default="small")
    p.add_argument("--language", default="zh", help="语言代码，auto 为自动识别")
    p = sub.add_parser("import-list", help="批量导入 UTF-8 文本，一行一个完整链接")
    p.add_argument("--file", required=True)
    p.add_argument("--source-type", choices=("collection", "like", "manual"), default="manual")
    p.add_argument("--limit", type=positive, default=20)
    p.add_argument("--asr-model", default="small")
    p.add_argument("--language", default="zh")
    p = sub.add_parser("sync", help="实验性同步自己已登录账号的抖音收藏")
    p.add_argument("--limit", type=positive, default=5, help="本次最多尝试的新增条目数")
    p.add_argument("--scan-limit", type=positive, default=200, help="从最新开始最多扫描的收藏条目数")
    p.add_argument("--asr-model", default="small")
    p.add_argument("--language", default="zh")
    p.add_argument("--show-browser", action="store_true")
    p = sub.add_parser("pending", help="列出已有转写、尚未完成知识卡的条目")
    p.add_argument("--limit", type=positive, default=20)
    p = sub.add_parser("show", help="读取单条原始材料")
    p.add_argument("id")
    p = sub.add_parser("commit", help="验证宿主生成的 JSON 知识卡并写 Markdown")
    p.add_argument("id")
    p.add_argument("--card", required=True)
    p = sub.add_parser("lookup", help="按原视频链接/本地文件检查已有索引，仅读取")
    p.add_argument("source")
    p = sub.add_parser("reindex", help="扫描现有笔记并预览索引；不重写笔记")
    p.add_argument("--apply", action="store_true", help="无冲突时应用索引与导航，旧版索引先备份")
    p = sub.add_parser("search", help="本地关键词与属性组合检索，不调用模型或联网")
    p.add_argument("--query", default="")
    p.add_argument("--tag")
    p.add_argument("--source-type", choices=("collection", "like", "manual"))
    p.add_argument("--processing-status", choices=("待整理", "已整理", "暂不处理"))
    p.add_argument("--verification-status", choices=("未核验", "部分核验", "已核验"))
    p.add_argument("--limit", type=positive, default=20)
    p = sub.add_parser("report", help="按知识卡完成日期生成摘要日报；同日日报变更会留备份")
    p.add_argument("--date", default=date.today().isoformat())
    sub.add_parser("status", help="显示条目状态，不暴露登录凭据")
    return parser


def execute(args):
    if getattr(args, "language", None) == "auto":
        args.language = None
    if args.command == "doctor":
        return {"python": sys.version.split()[0], "python_executable": sys.executable,
                "dependencies": {m: importlib.util.find_spec(m) is not None for m in ("yt_dlp", "faster_whisper", "playwright")},
                "core_ready": sys.version_info >= (3, 10), "network_tested": False,
                "note": "文本导入/提交/日报不需要可选依赖。doctor 不验证登录、平台接口或模型下载。"}
    root = workspace_at(args.workspace, create=args.command == "init")
    if args.command == "init":
        return {"workspace": str(root), "status": "ready", "scheduler_enabled": False}
    if args.command == "status":
        items = records(root)
        return {"workspace": str(root), "total": len(items),
                "pending": sum(i["status"] == "pending" for i in items),
                "completed": sum(i["status"] == "completed" for i in items),
                "browser_profile_exists": (root / "private" / "browser-profile").exists(),
                "scheduler": "not_managed_by_this_script"}
    if args.command == "pending":
        items = [r for r in records(root) if r["status"] == "pending"]
        return {"pending_total": len(items), "items": [
            {"id": r["id"], "title": r["title"], "record": str(record_path(root, r["id"]))}
            for r in items[:args.limit]]}
    if args.command == "show":
        return load_record(root, args.id)
    if args.command == "lookup":
        identity = source_identity(args.source)
        entry = index_module().lookup(root, identity)
        return {"found": entry is not None, "entry": entry}
    if args.command == "search":
        return index_module().search(root, args.query, args.tag, args.source_type,
                                     args.processing_status, args.verification_status, args.limit)
    if args.command == "reindex" and not args.apply:
        return index_module().reindex(root)
    with workspace_lock(root):
        if args.command == "login":
            return media_adapter().login(root)
        if args.command == "ingest":
            description = ""
            if args.description_file:
                path = Path(args.description_file)
                if path.stat().st_size > MAX_TEXT:
                    raise SkillError("原始描述超过 2 MB，请检查文件。")
                description = path.read_text(encoding="utf-8-sig")
            return ingest(root, args.source, args.title, args.author, args.source_url, args.asr_model, args.language,
                          source_type=args.source_type, description=description)
        if args.command == "import-list":
            path = Path(args.file)
            if path.stat().st_size > 1_000_000:
                raise SkillError("链接列表超过 1 MB，请拆分。")
            urls = [s.strip() for s in path.read_text(encoding="utf-8-sig").splitlines()
                    if s.strip() and not s.lstrip().startswith("#")]
            if len(urls) > args.limit:
                raise SkillError("列表长度超过 --limit；请明确提高限制或缩小列表。没有悄悄忽略尾部链接。")
            # Validate whole list before any network or write operation.
            urls = [clean_url(url) for url in urls]
            outcomes = []
            for url in urls:
                try:
                    outcomes.append(ingest(root, url, model=args.asr_model, language=args.language, source_type=args.source_type))
                except Exception as error:
                    outcomes.append({"source": url, "status": "failed", "error": safe_error(error)})
            return {"items": outcomes}
        if args.command == "sync":
            return run_sync(root, args)
        if args.command == "commit":
            return commit(root, args.id, read_json(args.card))
        if args.command == "reindex":
            return index_module().reindex(root, apply=True)
        if args.command == "report":
            return report(root, args.date)
    raise SkillError("未知命令。")


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = make_parser().parse_args(argv)
    try:
        result = execute(args)
        emit(result)
        return 1 if any(i.get("status") == "failed" for i in result.get("items", [])) else 0
    except KeyboardInterrupt:
        emit({"status": "interrupted", "error": "操作已中断；已保存的转写/笔记保留，未完成项可重试。"})
        return 130
    except Exception as error:
        emit({"status": "failed", "error": safe_error(error)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
