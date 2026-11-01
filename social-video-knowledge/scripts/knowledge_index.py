"""Rebuildable, local Markdown indexes. Never rewrites a knowledge note."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from urllib.parse import quote, unquote, urlsplit, urlunsplit, parse_qs, parse_qsl, urlencode


class KnowledgeError(Exception):
    pass


def safe_relative(root, relative):
    rel = str(relative).replace("\\", "/")
    parts = PurePosixPath(rel)
    if not rel or parts.is_absolute() or ":" in rel or ".." in parts.parts:
        raise KnowledgeError("索引必须使用知识库内的相对路径，禁止绝对路径或上级目录。")
    path = root.joinpath(*parts.parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise KnowledgeError("索引路径越出了当前知识库。")
    return path


def canonical_key(source):
    parsed = urlsplit(source)
    host = (parsed.hostname or "").lower()
    if host == "douyin.com" or host.endswith(".douyin.com"):
        match = re.search(r"/video/(\d+)", parsed.path)
        video_id = match.group(1) if match else parse_qs(parsed.query).get("modal_id", [""])[0]
        if video_id.isdigit():
            return video_id
    if parsed.scheme in ("http", "https"):
        ignored = {"fbclid", "gclid", "share_app_id", "share_link_id", "si", "feature"}
        query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k not in ignored]
        netloc = host + (f":{parsed.port}" if parsed.port else "")
        source = urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", urlencode(sorted(query)), ""))
    return "v-" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]


def _atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".index-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _write_with_backup(root, rel, text):
    path = safe_relative(root, rel)
    data = text.encode("utf-8")
    if path.exists():
        previous = path.read_bytes()
        if previous == data:
            return
        digest = hashlib.sha256(previous).hexdigest()[:16]
        backup = safe_relative(root, "系统/索引备份/" + path.stem + "-" + digest + path.suffix)
        if not backup.exists():
            backup.parent.mkdir(parents=True, exist_ok=True)
            with backup.open("xb") as stream:
                stream.write(previous)
    _atomic(path, text)


def load_index(root):
    path = safe_relative(root, "系统/索引映射.json")
    if not path.exists():
        return {}
    try:
        index = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        raise KnowledgeError("索引映射无法读取；没有覆盖，请检查原文件或从备份恢复。") from None
    if not isinstance(index, dict) or any(not isinstance(v, dict) or not v.get("path") for v in index.values()):
        raise KnowledgeError("索引映射不是预期的 ID → 笔记记录结构；没有覆盖。")
    for key, entry in index.items():
        safe_relative(root, entry["path"])
        tags = entry.get("tags", [])
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            raise KnowledgeError("索引标签应为字符串列表；没有覆盖原索引。")
        for field in ("path", "title", "author", "date", "source", "url", "source_url", "processing_status", "verification_status"):
            if field in entry and not isinstance(entry[field], str):
                raise KnowledgeError("索引文字属性类型无效；没有覆盖原索引。")
        source = entry.get("url") or entry.get("source_url")
        if str(key).removeprefix("dy-").isdigit() and source and canonical_key(source) != str(key).removeprefix("dy-"):
            raise KnowledgeError("索引数字 ID 与原视频链接不一致；需人工确认。")
    return index


def _entry_key(key, entry):
    if str(key).isdigit():
        return str(key)
    identity = str(entry.get("url") or entry.get("source_url") or "")
    if identity:
        return canonical_key(identity)
    return str(key).removeprefix("dy-")


def lookup(root, source):
    wanted = canonical_key(source)
    matches = [entry for key, entry in load_index(root).items() if _entry_key(key, entry) == wanted]
    if len({entry["path"] for entry in matches}) > 1:
        raise KnowledgeError("同一视频存在多个索引路径，需先人工处理冲突，不会合并或覆盖。")
    if matches:
        if not safe_relative(root, matches[0]["path"]).is_file():
            raise KnowledgeError("索引指向的笔记不存在。先运行 reindex 预览；不要把失效索引当作已完成。")
        return dict(matches[0])
    return None


def register(root, record, relative_note, tags):
    path = safe_relative(root, relative_note)
    if not path.is_file():
        raise KnowledgeError("笔记尚未落盘，不能登记成功索引。")
    key = canonical_key(record["source"])
    index = load_index(root)
    existing_keys = [k for k, v in index.items() if _entry_key(k, v) == key]
    if any(index[k]["path"] != relative_note for k in existing_keys):
        raise KnowledgeError("同视频已有其他笔记路径，未覆盖索引。请先查看冲突。")
    actual_key = existing_keys[0] if existing_keys else key
    card = record.get("card", {})
    entry = dict(index.get(actual_key, {}))
    entry.update(path=relative_note, id=record["id"], title=record["title"], author=record.get("author", ""),
                 tags=tags, date=record["created_at"][:10], source=record.get("source_type", "manual"),
                 url=record["source"], completed_at=record.get("completed_at", ""),
                 processing_status="已整理", verification_status=card.get("verification_status", "未核验"),
                 related_notes=card.get("related_notes", []))
    index[actual_key] = entry
    _write_with_backup(root, "系统/索引映射.json", json.dumps(index, ensure_ascii=False, indent=2) + "\n")
    return entry


def _inline(text):
    return re.sub(r"([\\`*\[\]<>!|#])", r"\\\1", " ".join(str(text).splitlines()))


def _link(title, relative):
    return f"[{_inline(title)}]({quote(relative.replace(chr(92), '/'), safe='/')})"


def _managed(root, filename, section, title, body):
    path = safe_relative(root, filename)
    text = path.read_text(encoding="utf-8-sig") if path.exists() else f"# {title}\n"
    start = f"<!-- BEGIN social-video-knowledge:{section} -->"
    end = f"<!-- END social-video-knowledge:{section} -->"
    if text.count(start) != text.count(end) or text.count(start) > 1:
        raise KnowledgeError(f"{filename} 的自动维护标记不完整；未覆盖，请先修复。")
    block = start + "\n" + body.strip() + "\n" + end
    if start in text:
        left, right = text.index(start), text.index(end)
        if right < left:
            raise KnowledgeError("自动维护标记顺序错误，未覆盖。")
        content = text[:left] + block + text[right + len(end):]
    else:
        content = text.rstrip() + "\n\n" + block + "\n"
    _write_with_backup(root, filename, content)


def refresh_report_index(root):
    path = safe_relative(root, "日报索引.md")
    old = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    outside = re.sub(r"<!-- BEGIN social-video-knowledge:reports -->.*?<!-- END social-video-knowledge:reports -->", "", old, flags=re.S)
    linked = {unquote(url).replace("\\", "/") for url in re.findall(r"\]\(([^)]+)\)", outside)}
    entries = []
    for folder in ("日报", "daily"):
        directory = safe_relative(root, folder)
        if not directory.exists():
            continue
        for file in directory.glob("*.md"):
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:-(?:收藏|喜欢|导入)日报)?\.md", file.name):
                continue
            relative = file.relative_to(root).as_posix()
            if relative not in linked:
                entries.append((file.name, relative))
    rows = ["- " + _link(Path(name).stem, relative) for name, relative in sorted(entries, reverse=True)]
    _managed(root, "日报索引.md", "reports", "视频日报索引", "\n".join(rows) or "暂无新增日报链接；原有手工链接保持不变。")
    return len(entries)


def refresh_knowledge_index(root):
    entries = sorted(load_index(root).values(), key=lambda e: (str(e.get("date", "")), e["path"]), reverse=True)
    lines = [f"当前登记 {len(entries)} 条笔记。此页是可重建导航，不替代原始笔记。", "", "## 最近收录", ""]
    for entry in entries[:20]:
        lines.append("- " + _link(entry.get("title") or Path(entry["path"]).stem, entry["path"]))
    for header, field, default in (("按来源", "source", "manual"), ("按处理状态", "processing_status", "待整理"),
                                    ("按核验状态", "verification_status", "未核验"), ("按标签", "tags", [])):
        groups = {}
        for entry in entries:
            values = (entry.get(field) or ["待分类"]) if field == "tags" else [entry.get(field) or default]
            for value in values:
                label = {"collection": "收藏", "like": "喜欢", "manual": "手动导入"}.get(value, value)
                groups.setdefault(str(label), []).append(entry)
        lines.extend(["", "## " + header, ""])
        for label, group in sorted(groups.items()):
            lines.extend([f"### {_inline(label)} · {len(group)}", ""])
            lines.extend("- " + _link(e.get("title") or Path(e["path"]).stem, e["path"]) for e in group)
    _managed(root, "知识索引.md", "knowledge", "视频知识索引", "\n".join(lines))
    return len(entries)


def _scalar(raw):
    raw = raw.strip()
    if raw in ("", "null", "~"):
        return ""
    if raw.startswith(('"', '[')):
        try:
            return json.loads(raw)
        except ValueError:
            # YAML flow-style plain strings (not arbitrary nested structures).
            if raw.startswith("[") and raw.endswith("]"):
                return [_scalar(item) for item in raw[1:-1].split(",") if item.strip()]
            raise KnowledgeError("不支持或损坏的属性值；请由 Agent 检查，不会猜测。") from None
    if raw.startswith("'"):
        if len(raw) < 2 or not raw.endswith("'"):
            raise KnowledgeError("单引号属性未闭合。")
        return raw[1:-1].replace("''", "'")
    if raw.startswith(("{", "|", ">", "&", "*", "!")):
        raise KnowledgeError("遇到复杂 YAML 属性，需人工确认后再入索引。")
    return raw.split(" #", 1)[0].strip()


def _metadata(text):
    lines = text.replace("\r\n", "\n").splitlines()
    if not lines or lines[0] != "---":
        raise KnowledgeError("缺少 YAML 属性头。")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise KnowledgeError("属性头没有结束标记。") from None
    values, active = {}, None
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.strip().startswith("- ") and active:
            if values[active] == "":
                values[active] = []
            if not isinstance(values[active], list):
                raise KnowledgeError("列表属性类型冲突。")
            values[active].append(_scalar(line.strip()[2:]))
            continue
        match = re.match(r"^([^\s:#][^:]*):\s*(.*)$", line)
        if not match:
            raise KnowledgeError("属性包含不支持的嵌套结构。")
        active, raw = match.groups()
        active = active.strip()
        if active in values:
            raise KnowledgeError("属性重复，需人工确认。")
        values[active] = _scalar(raw)
    return values


def _note_entry(root, path):
    if path.stat().st_size > 10_000_000:
        raise KnowledgeError("单篇笔记超过 10 MB，暂不自动索引。")
    text = path.read_text(encoding="utf-8-sig")
    meta = _metadata(text)
    for field in ("原视频", "source_url", "source", "条目ID", "aweme_id", "id", "title", "作者", "author",
                  "来源类型", "source_type", "沉淀时间", "observed_at", "created_at", "处理状态", "核验状态"):
        if field in meta and not isinstance(meta[field], str):
            raise KnowledgeError(f"属性 {field} 必须是文字，不能是列表或对象。")
    source = str(meta.get("原视频") or meta.get("source_url") or "")
    if not source and str(meta.get("source", "")).startswith(("https://", "http://", "local-sha256:")):
        source = meta["source"]
    raw_id = str(meta.get("条目ID") or meta.get("aweme_id") or meta.get("id") or "")
    if source and not source.startswith(("http://", "https://", "local-sha256:")):
        raise KnowledgeError("原视频不是有效的来源链接。")
    if not source:
        if raw_id.removeprefix("dy-").isdigit():
            source = "https://www.douyin.com/video/" + raw_id.removeprefix("dy-")
        elif not re.fullmatch(r"v-[a-f0-9]{24}", raw_id):
            raise KnowledgeError("没有稳定视频 ID 或原视频链接，不能按标题猜测合并。")
    key = canonical_key(source) if source else raw_id
    if raw_id and raw_id.removeprefix("dy-") != key:
        raise KnowledgeError("条目 ID 与原视频链接不一致。")
    title = re.search(r"^#\s+(.+)$", text, flags=re.M)
    title = str(meta.get("title") or (title.group(1) if title else path.stem))
    tags = meta.get("标签", meta.get("tags", [])) or []
    if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
        raise KnowledgeError("标签应为字符串列表。")
    raw_kind = meta.get("来源类型") or meta.get("source_type") or meta.get("source")
    kind = {"收藏": "collection", "喜欢": "like", "手动导入": "manual"}.get(raw_kind, raw_kind)
    if kind not in ("collection", "like", "manual"):
        kind = {"收藏": "collection", "喜欢": "like"}.get(path.relative_to(root).parts[0], "manual")
    timestamp = str(meta.get("沉淀时间") or meta.get("observed_at") or meta.get("created_at") or "")
    processing = meta.get("处理状态") or ("已整理" if meta.get("completed_at") else "待整理")
    verified = meta.get("核验状态", "未核验")
    if processing not in ("待整理", "已整理", "暂不处理") or verified not in ("未核验", "部分核验", "已核验"):
        raise KnowledgeError("整理或核验状态不在当前约定范围内。")
    return key, {"path": path.relative_to(root).as_posix(), "title": title,
                 "id": raw_id or ("dy-" + key if key.isdigit() else key),
                 "author": str(meta.get("作者") or meta.get("author") or ""), "tags": tags,
                 "date": timestamp[:10], "source": kind, "url": source,
                 "processing_status": processing, "verification_status": verified}


def reindex(root, apply=False):
    existing = load_index(root)
    proposed = {key: dict(value) for key, value in existing.items()}
    parsed, unresolved, conflicts = {}, [], []
    for folder in ("收藏", "喜欢", "notes"):
        directory = safe_relative(root, folder)
        if not directory.exists():
            continue
        for path in sorted(directory.rglob("*.md")):
            relative = path.relative_to(root).as_posix()
            try:
                safe_relative(root, relative)
                key, entry = _note_entry(root, path)
            except (KnowledgeError, UnicodeError, OSError) as error:
                unresolved.append({"path": relative, "reason": str(error)})
                continue
            if key in parsed and parsed[key]["path"] != entry["path"]:
                conflicts.append({"id": key, "paths": [parsed[key]["path"], entry["path"]]})
            parsed[key] = entry
    for key, entry in parsed.items():
        matches = [k for k, v in proposed.items() if _entry_key(k, v) == key]
        if len(matches) > 1:
            conflicts.append({"id": key, "duplicate_index_keys": matches})
        for old_key in matches:
            old = proposed[old_key]
            if old["path"] != entry["path"] and safe_relative(root, old["path"]).exists():
                conflicts.append({"id": key, "paths": [old["path"], entry["path"]]})
        target = matches[0] if matches else key
        combined = dict(proposed.get(target, {}))
        combined.update(entry)
        proposed[target] = combined
    for key, entry in proposed.items():
        if not safe_relative(root, entry["path"]).is_file():
            conflicts.append({"id": key, "missing_path": entry["path"]})
    changes = [{"id": key, "action": "update" if key in existing else "add",
                "old_path": existing.get(key, {}).get("path"), "path": entry["path"]}
               for key, entry in proposed.items() if existing.get(key) != entry]
    result = {"mode": "apply" if apply else "preview", "recognized_notes": len(parsed), "planned_changes": changes,
              "index_entries": len(proposed), "conflicts": conflicts, "unresolved": unresolved,
              "writes": [], "notes_rewritten": 0}
    if apply:
        if conflicts or unresolved:
            raise KnowledgeError("索引预览存在冲突或无法识别的笔记，未应用；请先运行 reindex 查看详情。")
        _write_with_backup(root, "系统/索引映射.json", json.dumps(proposed, ensure_ascii=False, indent=2) + "\n")
        refresh_knowledge_index(root)
        refresh_report_index(root)
        result["writes"] = ["系统/索引映射.json", "知识索引.md", "日报索引.md"]
    return result


def search(root, query="", tag=None, source_type=None, processing_status=None, verification_status=None, limit=20):
    results, warnings = [], []
    for key, entry in load_index(root).items():
        if tag and tag not in entry.get("tags", []):
            continue
        if source_type and entry.get("source") != source_type:
            continue
        if processing_status and entry.get("processing_status", "待整理") != processing_status:
            continue
        if verification_status and entry.get("verification_status", "未核验") != verification_status:
            continue
        path = safe_relative(root, entry["path"])
        if not path.is_file():
            warnings.append({"path": entry["path"], "reason": "索引路径失效，请先 reindex"})
            continue
        text = str(entry.get("title", ""))
        if query:
            if path.stat().st_size > 10_000_000:
                warnings.append({"path": entry["path"], "reason": "笔记超过 10 MB，跳过全文搜索"})
                continue
            text = path.read_text(encoding="utf-8-sig")
            if query.casefold() not in text.casefold():
                continue
        position = text.casefold().find(query.casefold()) if query else 0
        item = dict(entry, index_key=key, excerpt=" ".join(text[max(0, position - 30):position + 160].splitlines()))
        results.append(item)
    results.sort(key=lambda e: (str(e.get("date", "")), e["path"]), reverse=True)
    return {"total_matches": len(results), "items": results[:limit], "warnings": warnings,
            "mode": "local_keyword_and_metadata", "notes_modified": 0}
