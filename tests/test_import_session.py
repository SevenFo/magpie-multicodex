import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "multicodex"))

from controller import Controller
from runtime import read_json, save_json
import codex_import


def _line(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"


def _desktop_session(path, session_id="01a2c704-e062-7041-bedf-f35f0400787d", cwd="/tmp/example-project"):
    image = "data:image/png;base64,iVBORw0KGgo="
    lines = [
        {
            "timestamp": "2026-12-30T12:55:39.551Z",
            "type": "session_meta",
            "payload": {
                "account_scoped": True,
                "session_id": session_id,
                "id": session_id,
                "timestamp": "2026-12-30T12:55:39.551Z",
                "cwd": cwd,
                "originator": "Codex Desktop",
                "cli_version": "0.180.0",
                "source": "vscode",
                "model_provider": "openai",
            },
        },
        {
            "timestamp": "2026-12-30T12:55:39.600Z",
            "type": "turn_context",
            "payload": {"cwd": cwd, "model": "gpt-6.2-sol"},
        },
        {
            "timestamp": "2026-12-30T12:55:39.617Z",
            "type": "response_item",
            "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "hidden system"}]},
        },
        {
            "timestamp": "2026-12-30T12:55:39.620Z",
            "type": "response_item",
            "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>cwd</environment_context>"}]},
        },
        {
            "timestamp": "2026-12-30T12:55:40.000Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "please inspect the logs"},
                    {"type": "input_image", "image_url": image},
                ],
            },
        },
        {
            "timestamp": "2026-12-30T12:55:40.500Z",
            "type": "response_item",
            "payload": {
                "type": "reasoning",
                "summary": [{"type": "summary_text", "text": "private chain"}],
                "encrypted_content": "gAAAAAB-private-official-blob",
            },
        },
        {
            "timestamp": "2026-12-30T12:55:41.000Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "encrypted_content": "gAAAAAB-private-function",
                "name": "exec_command",
                "arguments": json.dumps({"cmd": "ls -la", "workdir": cwd}),
                "call_id": "call_1",
            },
        },
        {
            "timestamp": "2026-12-30T12:55:41.200Z",
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "call_1",
                "output": [{"type": "input_text", "text": "Wall time: 0.1s\nOutput:\n"}, {"type": "input_text", "text": "README.md\n"}],
            },
        },
        {
            "timestamp": "2026-12-30T12:55:42.000Z",
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "encrypted_content": "gAAAAAB-private-custom",
                "name": "apply_patch",
                "input": "*** Begin Patch\n*** End Patch",
                "call_id": "call_2",
            },
        },
        {
            "timestamp": "2026-12-30T12:55:42.200Z",
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call_output",
                "call_id": "call_2",
                "output": "Success",
            },
        },
        {
            "timestamp": "2026-12-30T12:55:43.000Z",
            "type": "response_item",
            "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "I checked the logs."}]},
        },
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(_line(line) for line in lines))
    return path, image


class ImportSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="multicodex-import-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.parent = patch.dict(
            os.environ,
            {
                "HOME": str(self.root / "home"),
                "MULTICODEX_NO_LAUNCHER": "1",
                "CXI_ROOT": str(self.root / "cxi"),
            },
        )
        self.parent.start()
        self.addCleanup(self.parent.stop)
        (self.root / "home").mkdir()
        self.c = Controller(self.root / "config/magpie", SOURCE)
        save_json(self.c.registry_path, {"plugins": [{"spec": str(SOURCE)}]})
        self.c.apply({
            "action": "add",
            "args": {"name": "jdt", "home": str(self.root / "homes/jdt"), "create": True},
        })
        self.entry = self.c.find("jdt")
        self.home = Path(self.entry["home"])
        self.home.joinpath("config.toml").write_text('model_provider = "magpie"\n')
        self.project = self.root / "home/project"
        self.project.mkdir()
        self.source_path, self.image = _desktop_session(
            Path(self.root / "home/.codex/sessions/2026/12/30/rollout-2026-12-30T20-55-15-01a2c704-e062-7041-bedf-f35f0400787d.jsonl"),
            cwd=str(self.project),
        )

    def _enable_state(self):
        save_json(Path(self.entry["state"]), {
            "schema": 1,
            "model": "jdcloud/deepseek-v4.1-flash-1214",
            "baseURL": "http://127.0.0.1:3425/backend-api/codex",
            "apiKey": "fixture-key",
        })

    def test_conversion_drops_encrypted_reasoning_and_keeps_conversation(self):
        self._enable_state()
        before = hashlib.sha256(self.source_path.read_bytes()).hexdigest()
        result = codex_import.import_session(
            self.c, self.entry["id"], source_id="01a2c704-e062-7041-bedf-f35f0400787d", mode="convert", lang="zh"
        )
        self.assertEqual(result["mode"], "convert")
        self.assertNotEqual(result["id"], "01a2c704-e062-7041-bedf-f35f0400787d")
        self.assertEqual(result["provider"], "magpie_cxi")
        self.assertIn("cxi jdt resume " + result["id"], result["command"])
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual(hashlib.sha256(self.source_path.read_bytes()).hexdigest(), before)

        raw = Path(result["path"]).read_text()
        self.assertNotIn("encrypted_content", raw)
        self.assertNotIn("private chain", raw)
        self.assertNotIn("hidden system", raw)
        self.assertNotIn("environment_context", raw)
        self.assertIn("please inspect the logs", raw)
        self.assertIn("I checked the logs.", raw)
        self.assertIn("ls -la", raw)
        self.assertIn("README.md", raw)
        self.assertIn(self.image, raw)

        meta = json.loads(raw.splitlines()[0])["payload"]
        self.assertEqual(meta["id"], result["id"])
        self.assertEqual(meta["session_id"], result["id"])
        self.assertEqual(meta["model_provider"], "magpie_cxi")
        self.assertEqual(meta["cwd"], str(self.project))

        items = codex_import.parse_codex_items(result["path"])
        self.assertEqual([item["kind"] for item in items], ["user", "call", "assistant", "assistant"])
        self.assertEqual(items[0]["text"], "please inspect the logs")
        self.assertEqual(items[0]["images"], [self.image])
        self.assertEqual(items[1]["shell"], "ls -la")
        self.assertEqual(items[1]["result"], "Wall time: 0.1s\nOutput:\n\nREADME.md\n")
        self.assertIn("[apply_patch]", items[2]["text"])
        self.assertIn("Success", items[2]["text"])

    def test_provider_falls_back_to_config_when_instance_is_not_connected(self):
        result = codex_import.import_session(self.c, self.entry["id"], source_path=str(self.source_path), mode="convert")
        self.assertEqual(result["provider"], "magpie")
        meta = json.loads(Path(result["path"]).read_text().splitlines()[0])["payload"]
        self.assertEqual(meta["model_provider"], "magpie")

    def test_import_is_reused_for_the_same_source_and_target(self):
        first = codex_import.import_session(self.c, self.entry["id"], source_path=str(self.source_path), mode="convert")
        second = codex_import.import_session(self.c, self.entry["id"], source_path=str(self.source_path), mode="convert")
        self.assertFalse(first["reused"])
        self.assertTrue(second["reused"])
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(list((self.home / "sessions").rglob("*.jsonl"))), 1)

    def test_prompt_mode_writes_transcript_and_fixed_init_prompt_command(self):
        result = codex_import.import_session(
            self.c, self.entry["id"], source_id="01a2c704-e062-7041-bedf-f35f0400787d", mode="prompt", lang="zh"
        )
        self.assertEqual(result["mode"], "prompt")
        transcript = Path(result["path"])
        self.assertEqual(transcript.parent, (self.home / "imports").resolve())
        body = transcript.read_text()
        self.assertIn("please inspect the logs", body)
        self.assertIn("I checked the logs.", body)
        self.assertNotIn("encrypted_content", body)
        self.assertNotIn("private chain", body)
        self.assertIn("请先阅读", result["command"])
        self.assertIn(str(transcript), result["command"])
        self.assertIn("cxi jdt ", result["command"])

    def test_import_from_another_registered_instance(self):
        other = self.root / "homes/other"
        self.c.apply({"action": "add", "args": {"name": "other", "home": str(other), "create": True}})
        other_entry = self.c.find("other")
        source = other / "sessions/2026/12/30/rollout-2026-12-30T10-00-00-11111111-2222-7333-8444-555555555555.jsonl"
        source.parent.mkdir(parents=True)
        source.write_text(self.source_path.read_text().replace(
            "01a2c704-e062-7041-bedf-f35f0400787d", "11111111-2222-7333-8444-555555555555"
        ))
        result = codex_import.list_sessions(self.c)
        ids = {item["id"] for item in result}
        self.assertIn("11111111-2222-7333-8444-555555555555", ids)
        self.assertIn("01a2c704-e062-7041-bedf-f35f0400787d", ids)
        target = codex_import.import_session(self.c, self.entry["id"], source_id="11111111-2222-7333-8444-555555555555")
        self.assertEqual(target["sourceLabel"], "other")
        self.assertTrue(Path(target["path"]).is_file())

    def test_sessions_action_lists_recent_sessions_and_titles(self):
        index = Path(self.root / "home/.codex/session_index.jsonl")
        index.write_text(json.dumps({"id": "01a2c704-e062-7041-bedf-f35f0400787d", "thread_name": "Desktop investigation"}) + "\n")
        result = self.c.apply({"action": "sessions", "args": {}})
        self.assertTrue(result.startswith("Found "))
        sessions = self.c.reply["sessions"]
        self.assertEqual(sessions[0]["title"], "Desktop investigation")
        self.assertEqual(sessions[0]["source"], "default")
        self.assertEqual(sessions[0]["id"], "01a2c704-e062-7041-bedf-f35f0400787d")

    def test_import_rejects_paths_outside_known_codex_homes(self):
        outside = self.root / "outside.jsonl"
        outside.write_text(self.source_path.read_text())
        with self.assertRaises(codex_import.ImportError_):
            codex_import.import_session(self.c, self.entry["id"], source_path=str(outside))

    def test_import_record_is_persisted_in_database(self):
        record = {"id": "req_12345678", "action": "import", "args": {
            "target": self.entry["id"],
            "sourceId": "01a2c704-e062-7041-bedf-f35f0400787d",
            "mode": "convert",
        }}
        registry = self.c.registry()
        self.c.own_entry(registry)["options"] = {"schema": 1, "request": record}
        save_json(self.c.registry_path, registry)
        self.c.process()
        options = self.c.own_entry(self.c.registry())["options"]
        self.assertTrue(options["result"]["ok"])
        data = options["result"]["data"]
        self.assertTrue(Path(data["path"]).is_file())
        saved = read_json(Path(self.c.db_path), {})
        self.assertTrue(saved["imports"])
        self.assertEqual(saved["imports"][-1]["result"]["id"], data["id"])


if __name__ == "__main__":
    unittest.main()
