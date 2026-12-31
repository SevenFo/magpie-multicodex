"""Import a Codex session from one CODEX_HOME into another.

The conversion follows Magpie's sessions carry (internal/sessions/carry_convert.go
in yetone/magpie): a Codex rollout is read into neutral items, reasoning and
other vendor-encrypted fields are left behind, and the conversation is written
as a new native Codex rollout in the target home.  A second mode writes a
Markdown transcript and returns a shell line that starts a fresh Codex session
with a fixed init prompt pointing at that transcript.
"""
import base64
import json
import os
import re
import shlex
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from runtime import atomic, read_json

RESULT_MAX = 64 << 10
SUMMARY_PREFIX = (
    "Another language model started to solve this problem and produced a "
    "summary of its thinking process. You also have access to the state of "
    "the tools that were used by that language model. Use this to build on "
    "the work that has already been done and avoid duplicating work. Here is "
    "the summary produced by the other language model, use the information "
    "in this summary to assist with your own analysis:"
)
MAGPIE_SUMMARY_MARK = "magpie1:"
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

CONTEXT_TAGS = {
    "environment_context": True,
    "user_instructions": True,
    "skill": True,
    "user_shell_command": True,
    "turn_aborted": True,
    "subagent_notification": True,
    "agent_message_board_notification": True,
    "in-app-browser-context": True,
    "external_codex_apps_open_page": True,
}


class ImportError_(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _stamp(at, now):
    at = at or now
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def _parse_stamp(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def uuid7():
    millis = int(time.time() * 1000) & ((1 << 48) - 1)
    rand = os.urandom(10)
    value = millis << 80
    value |= 0x7 << 76
    value |= (int.from_bytes(rand[:2], "big") & 0x0FFF) << 64
    value |= 0x2 << 62
    value |= int.from_bytes(rand[2:], "big") & ((1 << 62) - 1)
    return str(uuid.UUID(int=value))


def _rand_hex(n):
    return os.urandom(n).hex()


def _cut_result(text):
    data = text.encode("utf-8")
    if len(data) <= RESULT_MAX:
        return text
    cut = RESULT_MAX
    while cut > 0 and data[cut] & 0xC0 == 0x80:
        cut -= 1
    return data[:cut].decode("utf-8", "ignore") + "\n[…]"


def _fence(text):
    fence = "```"
    while fence in text:
        fence += "`"
    return fence + "\n" + text + "\n" + fence


def _pretty(raw):
    if isinstance(raw, (dict, list)):
        raw = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    if not isinstance(raw, str) or not raw or len(raw) > 4000:
        return raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    try:
        return json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return raw


def _shell_line(argv):
    if isinstance(argv, list) and len(argv) == 3 and argv[1] in ("-lc", "-c"):
        return str(argv[2])
    if not isinstance(argv, list):
        return str(argv)
    return " ".join(shlex.quote(str(arg)) for arg in argv)


def _codex_wrap(text):
    if text in ("</image>", "</audio>"):
        return True
    return (
        (text.startswith("<image name=") or text.startswith("<audio name="))
        and text.endswith(">")
        and "\n" not in text
    )


def _codex_own_words(text):
    stripped = text.strip()
    if not stripped or stripped.startswith("# AGENTS.md"):
        return True
    if not stripped.startswith("<"):
        return False
    tag = stripped[1:]
    index = len(tag)
    for char in "> \n":
        found = tag.find(char)
        if 0 <= found < index:
            index = found
    return CONTEXT_TAGS.get(tag[:index], False)


def _codex_output(raw):
    if isinstance(raw, list):
        parts = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            kind = item.get("type", "")
            text = item.get("text") or item.get("output") or ""
            if kind in ("input_text", "output_text", "text", ""):
                parts.append(text)
            elif kind in ("input_image", "image"):
                parts.append("[image]")
            elif text:
                parts.append(text)
        if parts:
            return "\n".join(parts)
        return json.dumps(raw, ensure_ascii=False)
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        content, output = raw.get("content"), raw.get("output")
        if isinstance(content, str) and content:
            return content
        if isinstance(output, str) and output:
            return output
    if raw is None:
        return ""
    return json.dumps(raw, ensure_ascii=False)


def _codex_item(payload, at):
    if not isinstance(payload, dict):
        return []
    kind = payload.get("type")
    if kind == "message":
        words, images = [], []
        content = payload.get("content")
        if isinstance(content, str):
            words.append(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = part.get("type")
                if ptype in ("input_text", "output_text", "text"):
                    text = part.get("text") or ""
                    if not _codex_wrap(text):
                        words.append(text)
                elif ptype == "input_image":
                    url = part.get("image_url") or ""
                    if isinstance(url, str) and url.startswith("data:"):
                        images.append(url)
        text = "\n".join(words)
        role = payload.get("role")
        if role == "user":
            if _codex_own_words(text) and not images:
                return []
            if _codex_own_words(text):
                text = ""
            return [{"kind": "user", "text": text, "images": images, "at": at}]
        if role == "assistant":
            if not text.strip():
                return []
            return [{"kind": "assistant", "text": text, "at": at}]
        return []
    if kind == "function_call":
        name = payload.get("name") or ""
        arguments = payload.get("arguments") or ""
        item = {
            "kind": "call",
            "name": name,
            "id": payload.get("call_id") or "",
            "input": _pretty(arguments),
            "shell": "",
            "workdir": "",
            "at": at,
        }
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else arguments
        except (TypeError, ValueError):
            args = None
        if isinstance(args, dict):
            workdir = args.get("workdir") or args.get("working_directory")
            if isinstance(workdir, str):
                item["workdir"] = workdir
            if name == "exec_command" and isinstance(args.get("cmd"), str):
                item["shell"] = args["cmd"]
            elif name in ("shell", "container.exec"):
                command = args.get("command")
                if isinstance(command, list):
                    item["shell"] = _shell_line(command)
                elif isinstance(command, str):
                    item["shell"] = command
            elif name == "shell_command":
                command = args.get("command")
                if isinstance(command, str):
                    item["shell"] = command
                elif isinstance(command, list):
                    item["shell"] = _shell_line(command)
        return [item]
    if kind == "custom_tool_call":
        return [{
            "kind": "call",
            "name": payload.get("name") or "",
            "id": payload.get("call_id") or "",
            "input": payload.get("input") or "",
            "shell": "",
            "workdir": "",
            "at": at,
        }]
    if kind == "local_shell_call":
        action = payload.get("action") or {}
        command = action.get("command") if isinstance(action, dict) else []
        return [{
            "kind": "call",
            "name": "shell",
            "id": payload.get("call_id") or "",
            "input": " ".join(str(x) for x in command) if isinstance(command, list) else str(command),
            "shell": _shell_line(command),
            "workdir": (action.get("working_directory") or "") if isinstance(action, dict) else "",
            "at": at,
        }]
    if kind in ("function_call_output", "custom_tool_call_output"):
        return [{
            "kind": "result",
            "id": payload.get("call_id") or "",
            "text": _codex_output(payload.get("output")),
            "at": at,
        }]
    if kind in ("compaction", "compaction_summary"):
        encrypted = payload.get("encrypted_content") or ""
        if isinstance(encrypted, str) and encrypted.startswith(MAGPIE_SUMMARY_MARK):
            try:
                summary = base64.b64decode(encrypted[len(MAGPIE_SUMMARY_MARK):]).decode("utf-8", "replace")
            except Exception:
                return []
            return [{"kind": "user", "text": SUMMARY_PREFIX + "\n" + summary, "images": [], "at": at}]
    return []


def _pair(items):
    at = {}
    out = []
    for item in items:
        kind = item.get("kind")
        if kind == "call":
            identity = item.get("id") or ""
            if identity:
                at[identity] = len(out)
            out.append(item)
        elif kind == "result":
            index = at.get(item.get("id") or "")
            if index is not None and not out[index].get("done"):
                out[index]["result"] = _cut_result(item.get("text") or "")
                out[index]["isError"] = bool(item.get("isError"))
                out[index]["done"] = True
        else:
            out.append(item)
    return out


def parse_codex_items(path):
    items = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            at = _parse_stamp(entry.get("timestamp"))
            kind = entry.get("type")
            if kind == "response_item":
                items.extend(_codex_item(entry.get("payload") or {}, at))
            elif kind == "compacted":
                payload = entry.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                replacement = payload.get("replacement_history")
                if isinstance(replacement, list):
                    items = []
                    for raw in replacement:
                        items.extend(_codex_item(raw, at))
                elif payload.get("message"):
                    kept = [item for item in items if item.get("kind") == "user"]
                    kept.append({
                        "kind": "user",
                        "text": SUMMARY_PREFIX + "\n" + payload["message"],
                        "images": [],
                        "at": at,
                    })
                    items = kept
    return _pair(items)


def _says_something(items):
    return any(item.get("kind") == "user" for item in items)


def _note(item):
    parts = [f"[{item.get('name') or 'tool'}]\n"]
    text = (item.get("input") or "").strip()
    if text:
        parts.append(_fence(item["input"]))
    if item.get("done"):
        parts.append("\n[error]\n" if item.get("isError") else "\n[result]\n")
        parts.append(_fence(item.get("result") or ""))
    return "".join(parts)


def _codex_version():
    if hasattr(_codex_version, "value"):
        return _codex_version.value
    version = "0.0.0"
    try:
        done = subprocess.run(["codex", "--version"], capture_output=True, text=True, timeout=5)
        match = re.search(r"\d+\.\d+\.\d+", done.stdout + done.stderr)
        if match:
            version = match.group(0)
    except Exception:
        pass
    _codex_version.value = version
    return version


def _toml_unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        if value[0] == '"':
            try:
                return json.loads(value)
            except ValueError:
                return value[1:-1]
        return value[1:-1]
    return value


def _config_provider_fallback(text):
    provider = profile = ""
    profiles = {}
    table = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            table = line.strip("[]").strip()
            continue
        if "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        value = _toml_unquote(value.split("#", 1)[0].strip()) if value.startswith(('"', "'")) else value
        if table == "":
            if key == "model_provider":
                provider = value
            elif key == "profile":
                profile = value
        elif table.startswith("profiles.") and key == "model_provider":
            profiles[table[len("profiles."):]] = value
    if profile and profiles.get(profile):
        return profiles[profile]
    return provider or "openai"


def config_provider(home):
    path = Path(home) / "config.toml"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "openai"
    try:
        import tomllib

        data = tomllib.loads(text)
        profile = data.get("profile") or ""
        profiles = data.get("profiles") or {}
        if profile and isinstance(profiles, dict):
            entry = profiles.get(profile)
            if isinstance(entry, dict) and entry.get("model_provider"):
                return str(entry["model_provider"])
        return str(data.get("model_provider") or "openai")
    except Exception:
        return _config_provider_fallback(text)


def effective_provider(entry):
    """The model_provider the target instance launches Codex with.

    A managed instance whose state selects a Magpie model is started by the
    runtime hook with -c model_provider="magpie_cxi"; otherwise Codex uses
    config.toml's provider (profile included).
    """
    state_path = entry.get("state")
    if state_path:
        try:
            state = read_json(Path(state_path), {})
        except Exception:
            state = {}
        if (
            isinstance(state, dict)
            and state.get("schema") == 1
            and state.get("model")
            and state.get("apiKey")
            and isinstance(state.get("baseURL"), str)
            and state["baseURL"].rstrip("/").endswith("/backend-api/codex")
        ):
            return "magpie_cxi"
    return config_provider(Path(entry["home"]))


def _write_new(path, lines):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists() or path.is_symlink():
        raise ImportError_(f"{path} is there already")
    atomic(path, "".join(line + "\n" for line in lines), 0o600)


def _json_line(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def write_codex_session(home, provider, cwd, items, now=None):
    home = Path(home)
    now = now or datetime.now().astimezone()
    identity = uuid7()
    local = now.astimezone()
    path = (
        home / "sessions" / local.strftime("%Y") / local.strftime("%m") / local.strftime("%d")
        / f"rollout-{local.strftime('%Y-%m-%dT%H-%M-%S')}-{identity}.jsonl"
    )
    stamp = _stamp(now, now)
    version = _codex_version()
    lines = [_json_line({
        "timestamp": stamp,
        "type": "session_meta",
        "payload": {
            "session_id": identity,
            "id": identity,
            "timestamp": stamp,
            "cwd": cwd,
            "originator": "codex_cli_rs",
            "cli_version": version,
            "source": "cli",
            "model_provider": provider,
        },
    })]

    def add(at, kind, payload):
        lines.append(_json_line({
            "timestamp": _stamp(at, now),
            "type": kind,
            "payload": payload,
        }))

    def say(at, text):
        add(at, "response_item", {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text}],
        })
        add(at, "event_msg", {"type": "agent_message", "message": text})

    for item in items:
        at = item.get("at")
        kind = item.get("kind")
        if kind == "user":
            text = item.get("text") or ""
            content = []
            images = []
            if text:
                content.append({"type": "input_text", "text": text})
            for image in item.get("images") or []:
                if isinstance(image, str) and image.startswith("data:"):
                    content.append({"type": "input_image", "image_url": image})
                    images.append(image)
            add(at, "response_item", {"type": "message", "role": "user", "content": content})
            add(at, "event_msg", {
                "type": "user_message",
                "message": text,
                "images": images,
                "local_images": [],
                "text_elements": [],
            })
        elif kind == "assistant":
            say(at, item.get("text") or "")
        elif kind == "call":
            if not item.get("shell"):
                say(at, _note(item))
                continue
            call_id = "call_" + _rand_hex(12)
            workdir = item.get("workdir") or cwd
            add(at, "response_item", {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps({"cmd": item["shell"], "workdir": workdir}, ensure_ascii=False),
                "call_id": call_id,
            })
            output = item.get("result") if item.get("done") else "[no output was recorded]"
            add(at, "response_item", {
                "type": "function_call_output",
                "call_id": call_id,
                "output": output or "",
            })
    _write_new(path, lines)
    return {"id": identity, "path": str(path), "provider": provider, "cwd": cwd}


def _read_meta(path):
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for index, line in enumerate(handle):
            if index >= 8:
                break
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("type") == "session_meta":
                payload = entry.get("payload") or {}
                if isinstance(payload, dict):
                    return payload
    return {}


def _first_user_text(path):
    """The first user message Magpie would carry, for a readable title."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            budget = 1 << 20
            for line in handle:
                budget -= len(line)
                if budget <= 0:
                    break
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                kind = entry.get("type")
                payload = entry.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                text = ""
                if kind == "event_msg" and payload.get("type") == "user_message":
                    text = payload.get("message") or ""
                elif kind == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
                    content = payload.get("content")
                    if isinstance(content, list):
                        words = []
                        for part in content:
                            if isinstance(part, dict) and part.get("type") in ("input_text", "text"):
                                candidate = part.get("text") or ""
                                if not _codex_wrap(candidate):
                                    words.append(candidate)
                        text = "\n".join(words)
                    elif isinstance(content, str):
                        text = content
                if text and not _codex_own_words(text):
                    text = " ".join(text.split())
                    if text:
                        return text[:110]
    except OSError:
        pass
    return ""


def _index_titles(home):
    titles = {}
    path = Path(home) / "session_index.jsonl"
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("id") and entry.get("thread_name"):
                titles[entry["id"]] = entry["thread_name"]
    except OSError:
        pass
    return titles


def known_homes(controller):
    homes = [{
        "label": "default",
        "default": True,
        "home": str((Path.home() / ".codex").resolve()),
    }]
    for entry in controller.db.get("instances", []):
        homes.append({
            "label": entry["name"],
            "instance": entry["id"],
            "home": str(Path(entry["home"]).resolve()),
        })
    seen = set()
    result = []
    for item in homes:
        if item["home"] in seen:
            continue
        seen.add(item["home"])
        result.append(item)
    return result


def list_sessions(controller, per_home=25, limit=80):
    entries = []
    for source in known_homes(controller):
        home = Path(source["home"])
        if not home.is_dir():
            continue
        titles = _index_titles(home)
        files = []
        for pattern in ("sessions/**/*.jsonl", "archived_sessions/*.jsonl"):
            for path in home.glob(pattern):
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    files.append((path.stat().st_mtime_ns, path))
                except OSError:
                    continue
        files.sort(reverse=True, key=lambda pair: pair[0])
        for mtime_ns, path in files[:per_home]:
            meta = _read_meta(path)
            identity = meta.get("id") or meta.get("session_id") or ""
            if not identity:
                match = re.search(
                    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\.jsonl$",
                    path.name,
                )
                if match:
                    identity = match.group(1)
            if not identity:
                continue
            title = titles.get(identity) or _first_user_text(path) or identity[:8]
            updated = datetime.fromtimestamp(mtime_ns / 1e9, tz=timezone.utc).isoformat()
            entries.append({
                "id": identity,
                "title": title,
                "cwd": meta.get("cwd") or "",
                "source": source["label"],
                "sourceLabel": source["label"],
                "home": source["home"],
                "instance": source.get("instance", ""),
                "path": str(path),
                "updated": updated,
                "size": path.stat().st_size if path.exists() else 0,
                "archived": "archived_sessions" in path.parts,
                "provider": meta.get("model_provider") or "",
                "originator": meta.get("originator") or "",
            })
    entries.sort(key=lambda item: item["updated"], reverse=True)
    deduped = []
    seen = set()
    for item in entries:
        key = (item["home"], item["id"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped[:limit]


def _valid_source_id(value):
    value = str(value or "").strip()
    if not value or len(value) > 128 or any(c in value for c in "/\\\0\r\n"):
        raise ImportError_("Enter a session ID (UUID) or session name")
    return value


def _under_home(path, home):
    try:
        path.relative_to(home)
        return True
    except ValueError:
        return False


def _resolve_source_path(controller, source_path):
    if not source_path:
        return None
    raw = Path(os.path.expanduser(str(source_path)))
    if raw.is_symlink():
        raise ImportError_("The source session must be a regular file")
    path = raw.resolve()
    if path.suffix != ".jsonl" or not path.is_file():
        raise ImportError_("The source session must be a Codex .jsonl file")
    for source in known_homes(controller):
        home = Path(source["home"])
        for root in (home / "sessions", home / "archived_sessions"):
            if _under_home(path, root):
                return path
    raise ImportError_("Only sessions in a known Codex home can be imported")


def _find_by_id(controller, source_id):
    source_id = _valid_source_id(source_id)
    candidates = []
    for source in known_homes(controller):
        home = Path(source["home"])
        if not home.is_dir():
            continue
        wanted = source_id
        if not UUID_RE.match(source_id):
            titles = _index_titles(home)
            for identity, title in titles.items():
                if title == source_id:
                    wanted = identity
                    break
        for pattern in ("sessions/**/*.jsonl", "archived_sessions/*.jsonl"):
            for path in home.glob(pattern):
                if path.is_symlink() or not path.is_file():
                    continue
                if not path.name.endswith(f"{wanted}.jsonl"):
                    continue
                meta = _read_meta(path)
                if meta.get("id") != wanted and meta.get("session_id") != wanted and _id_from_name(path.name) != wanted:
                    continue
                try:
                    candidates.append((path.stat().st_mtime_ns, path))
                except OSError:
                    continue
    if not candidates:
        raise ImportError_(f"No Codex session {source_id} in ~/.codex or a registered instance")
    candidates.sort(reverse=True, key=lambda pair: pair[0])
    return candidates[0][1]


def _id_from_name(name):
    match = re.search(
        r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\.jsonl$",
        name,
    )
    return match.group(1) if match else ""


def _transcript(path, meta, items, source_path):
    lines = [
        f"# Imported Codex session {meta.get('id') or meta.get('session_id') or ''}",
        "",
        f"- Source: `{source_path}`",
        f"- Working directory: `{meta.get('cwd') or ''}`",
        f"- Exported: {_stamp(_now(), _now())}",
        "",
        "The conversation below is a portable transcript. Reasoning and other vendor-encrypted",
        "fields are intentionally left out.",
        "",
    ]
    for item in items:
        kind = item.get("kind")
        if kind == "user":
            lines.append("## User")
            lines.append("")
            text = item.get("text") or ""
            if text:
                lines.append(text)
            images = item.get("images") or []
            if images:
                lines.append(f"({len(images)} image attachment(s) omitted)")
            lines.append("")
        elif kind == "assistant":
            lines.append("## Assistant")
            lines.append("")
            lines.append(item.get("text") or "")
            lines.append("")
        elif kind == "call":
            lines.append(f"### Tool call: {item.get('name') or 'tool'}")
            lines.append("")
            lines.append(_note(item))
            lines.append("")
    atomic(path, "\n".join(lines) + "\n", 0o600)


def prompt_text(transcript, source_id, source_path, lang):
    if str(lang).startswith("zh"):
        return (
            "请先阅读这份从 Codex 会话导出的对话记录：\n"
            f"{transcript}\n\n"
            f"它来自会话 {source_id}，原始 rollout 文件在 {source_path}。"
            "请理解其中已经完成的工作、关键结论和未完成事项，然后在此基础上继续。"
            "开始时先用一两句话确认你理解的内容，再接着做下一步。"
        )
    return (
        "Please read this exported conversation transcript first:\n"
        f"{transcript}\n\n"
        f"It comes from Codex session {source_id}; the original rollout is at {source_path}. "
        "Use it to understand what has been done, the key decisions and what remains, then continue "
        "from there. Start with a brief confirmation of your understanding before doing the next step."
    )


def _record_key(source, target, provider, mode):
    stat = source.stat()
    return f"{source}|{stat.st_size}|{stat.st_mtime_ns}|{target['id']}|{provider}|{mode}"


def import_session(controller, target_id, source_id=None, source_path=None, mode="convert",
                   lang="en", now=None):
    if mode not in ("convert", "prompt"):
        raise ImportError_("Unsupported import mode")
    target = controller.find(target_id)
    target_home = Path(target["home"]).resolve()
    if not target_home.is_dir():
        raise ImportError_("The target instance directory does not exist")
    source = None
    if source_path:
        try:
            source = _resolve_source_path(controller, source_path)
        except ImportError_:
            if not source_id:
                raise
    if source is None:
        source = _find_by_id(controller, source_id)
    if source.is_symlink() or not source.is_file():
        raise ImportError_("The source session could not be read")
    meta = _read_meta(source)
    identity = meta.get("id") or meta.get("session_id") or _id_from_name(source.name) or ""
    if not identity:
        raise ImportError_("The source file has no session_meta")
    source_label = next(
        (item["label"] for item in known_homes(controller)
         if _under_home(source, Path(item["home"]))),
        "",
    )
    cwd = meta.get("cwd") or ""
    if not cwd or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        cwd = str(Path.home())
    provider = effective_provider(target)
    key = _record_key(source, target, provider, mode)
    imports = controller.db.setdefault("imports", [])
    for record in reversed(imports):
        if record.get("key") == key and Path(record.get("path", "")).exists():
            result = dict(record.get("result") or {})
            result["reused"] = True
            return result
    items = parse_codex_items(source)
    if not _says_something(items):
        raise ImportError_("Nothing was said in this session")
    alias = target.get("alias") or target["name"]
    base = {
        "sourceId": identity,
        "sourcePath": str(source),
        "sourceLabel": source_label,
        "cwd": cwd,
        "targetId": target["id"],
        "targetName": target["name"],
        "mode": mode,
        "reused": False,
    }
    if mode == "convert":
        written = write_codex_session(target_home, provider, cwd, items, now=now)
        result = {
            **base,
            "id": written["id"],
            "path": written["path"],
            "provider": provider,
            "command": "cxi " + shlex.quote(alias) + " resume " + shlex.quote(written["id"]),
        }
    else:
        transcript = target_home / "imports" / (identity + ".md")
        transcript.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _transcript(transcript, meta, items, source)
        prompt = prompt_text(transcript, identity, source, lang)
        run = "cxi " + shlex.quote(alias) + " " + shlex.quote(prompt)
        if os.path.isdir(cwd):
            run = "cd " + shlex.quote(cwd) + " && " + run
        result = {
            **base,
            "id": "",
            "path": str(transcript),
            "provider": provider,
            "command": run,
        }
    imports.append({"key": key, "created": _stamp(_now(), _now()), "result": result})
    controller.db["imports"] = imports[-50:]
    return result
