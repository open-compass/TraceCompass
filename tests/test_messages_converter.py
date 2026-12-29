import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from converter.messages import convert_trajectory, main


def transcript(text):
    return {"messages": [{"role": "user", "content": text}, {"role": "assistant", "content": "done"}]}


def call(identifier, arguments):
    return {"id": identifier, "function": {"name": "lookup", "arguments": arguments}}


class MessagesConverterTests(unittest.TestCase):
    def test_context_parallel_tools_and_out_of_order_results(self):
        record = {"instructions": "instruction", "tools": [{"type": "function"}], "messages": [
            {"role": "developer", "content": "context"},
            {"role": "user", "content": [{"type": "text", "text": "question"}]},
            {"role": "assistant", "reasoning_details": [{"type": "thinking", "thinking": "plan"}],
             "tool_calls": [call("a", '{"n":1}'), call("b", '{"broken')]},
            {"role": "tool", "tool_call_id": "b", "content": "second", "exit_code": 2},
            {"role": "assistant", "content": "intermediate"},
            {"role": "tool", "tool_call_id": "a", "content": "first"},
        ]}
        result, warnings = convert_trajectory(record)
        self.assertEqual(result["schema_version"], "ACTF_v1.0")
        a, b = result["steps"]
        self.assertEqual((a["step_id"], b["step_id"]), (1, 2))
        self.assertEqual(a["system_prompt"], "instruction\ncontext")
        self.assertEqual(a["user_content"], "question")
        self.assertEqual(a["tool_definitions"], record["tools"])
        assistant = a["assistant_content"]
        self.assertEqual(assistant["reasoning_content"], "plan")
        self.assertEqual([c["function"]["arguments"] for c in assistant["tool_calls"]], [{"n": 1}, '{"broken'])
        self.assertEqual([o["tool_call_id"] for o in a["observation"]], ["b", "a"])
        self.assertEqual(a["observation"][0]["exit_code"], 2)
        self.assertEqual(b["observation"], [])
        self.assertEqual(warnings, [])

    def test_unanswered_call_and_trailing_context_keep_warnings(self):
        record = {"messages": [{"role": "assistant", "tool_calls": [call("a", {})]},
                               {"role": "user", "content": "follow up"}], "termination": "stopped"}
        result, warnings = convert_trajectory(record)
        first, last = result["steps"]
        self.assertEqual(first["calls_without_recorded_result"], ["a"])
        self.assertTrue(last["context_only"])
        self.assertEqual(last["termination"], "stopped")
        self.assertEqual(len(warnings), 2)

    def test_rejects_invalid_shapes_and_ambiguous_or_unknown_call_ids(self):
        for record in ([], {"messages": [{"role": "user", "content": "prompt"}]},
                       {"messages": [{"role": "assistant", "content": " "}]},
                       {"messages": [{"role": "assistant", "tool_calls": [call("a", {}), call("a", {})]}]},
                       {"messages": [{"role": "assistant", "content": "hello"},
                                     {"role": "tool", "tool_call_id": "unknown", "content": "value"}]}):
            with self.subTest(record=record), self.assertRaises(ValueError):
                convert_trajectory(record)


class MessagesCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.input = self.folder / "inputs"
        self.input.mkdir()
        self.output = self.folder / "outputs"

    def run_cli(self, source, dest, *extra):
        self.stderr = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(self.stderr):
            return main(["-i", str(source), "-o", str(dest), *extra])

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_recursive_mixed_formats_same_stem_sidecars_and_line_numbers(self):
        (self.input / "batch.json").write_text(json.dumps(transcript("one")), encoding="utf-8")
        nested = self.input / "nested"
        nested.mkdir()
        (nested / "extra.json").write_text(json.dumps(transcript("nested")), encoding="utf-8")
        (self.input / "ignored.source.json").write_text("not a record", encoding="utf-8")
        rows = [transcript("two"), transcript("three")]
        (self.input / "batch.jsonl").write_text("\n\n".join(map(json.dumps, rows)), encoding="utf-8-sig")
        self.assertEqual(self.run_cli(self.input, self.output), 0)
        self.assertFalse((self.output / "nested").exists())
        self.assertEqual(self.run_cli(self.input, self.output, "--recursive", "--overwrite"), 0)
        self.assertTrue((self.output / "nested/extra.json").is_file())
        self.assertFalse((self.output / "ignored.source.json").exists())
        self.assertEqual(self.read(self.output / "batch.source.json")["source"], transcript("one"))
        records = self.read(self.output / "batch.jsonl.source.json")["records"]
        self.assertEqual([r["source"] for r in records], rows)
        self.assertEqual([r["line"] for r in records], [1, 3])
        converted = [json.loads(line) for line in (self.output / "batch.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([item["steps"][0]["user_content"] for item in converted], ["two", "three"])

    def test_late_failure_does_not_publish_partial_or_replace_existing_outputs(self):
        source = self.input / "x.jsonl"
        dest = self.folder / "converted.jsonl"
        sidecar = dest.with_name("converted.jsonl.source.json")
        data = json.dumps(transcript("private synthetic marker"))
        source.write_text(data + "\n\n{", encoding="utf-8")
        self.assertEqual(self.run_cli(source, dest), 1)
        self.assertFalse(dest.exists())
        self.assertFalse(sidecar.exists())
        self.assertIn("line 3", self.stderr.getvalue())
        self.assertNotIn("private synthetic marker", self.stderr.getvalue())
        for path in (dest, sidecar):
            path.write_text("previous", encoding="utf-8")
        self.assertEqual(self.run_cli(source, dest, "--overwrite"), 1)
        self.assertEqual([p.read_text(encoding="utf-8") for p in (dest, sidecar)], ["previous", "previous"])

    def test_existing_sidecar_and_input_collision_protected(self):
        source = self.input / "source.json"
        source.write_text(json.dumps(transcript("test")), encoding="utf-8")
        dest = self.folder / "converted.json"
        sidecar = dest.with_suffix(".source.json")
        sidecar.write_text("keep", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_cli(source, dest)
        self.assertFalse(dest.exists())
        self.assertEqual(sidecar.read_text(encoding="utf-8"), "keep")
        with self.assertRaises(SystemExit):
            self.run_cli(source, source, "--overwrite")
        with self.assertRaises(SystemExit):
            self.run_cli(self.input, self.input / "converted", "--recursive")
        self.assertEqual(self.run_cli(source, dest, "--overwrite"), 0)
        self.assertEqual(self.read(dest)["schema_version"], "ACTF_v1.0")
        self.assertEqual(self.read(sidecar)["source"], transcript("test"))


if __name__ == "__main__":
    unittest.main()
