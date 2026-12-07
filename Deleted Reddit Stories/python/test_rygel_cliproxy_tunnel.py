import base64
import importlib.util
import io
import json
import random
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from PIL import Image

HELPER = Path(r"C:/Users/josep/.hermes/scripts/rygel-imagegen.py")
SPEC = importlib.util.spec_from_file_location("rygel_imagegen_tested", HELPER)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class RygelCLIProxyTunnelTests(unittest.TestCase):
    def test_fallback_routes_sunburst_max_over_ssh_tunnel_without_cli_key_in_args(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            outdir = td / "output"
            tmpdir = td / "scratch"
            tmpdir.mkdir()
            image_path = td / "mock.png"
            pixels = random.Random(2026).randbytes(128 * 72 * 3)
            Image.frombytes("RGB", (128, 72), pixels).save(image_path)
            calls = {}

            def fake_ssh(command, timeout=None):
                return subprocess.CompletedProcess(command, 0, "READY", "")

            def fake_scp_up(local, remote, timeout=400):
                calls.setdefault("uploads", []).append((str(local), remote))
                return subprocess.CompletedProcess([], 0, "", "")

            def fake_run(command, capture_output=True, text=True, input=None, timeout=None):
                calls["ssh_args"] = command
                calls["stdin"] = input
                return subprocess.CompletedProcess(command, 0, '{"ok":true,"endpoint":"images/generations"}\n', "")

            def fake_scp_down(remote, local, timeout=400):
                Path(local).write_bytes(image_path.read_bytes())
                calls["download"] = remote
                return subprocess.CompletedProcess([], 0, "", "")

            with patch.object(MOD, "_cliproxyapi_key", return_value="unit-test-secret"), \
                 patch.object(MOD, "ssh", side_effect=fake_ssh), \
                 patch.object(MOD, "scp_up", side_effect=fake_scp_up), \
                 patch.object(MOD, "scp_down", side_effect=fake_scp_down), \
                 patch.object(MOD, "remote_rm", return_value=True), \
                 patch.object(MOD.subprocess, "run", side_effect=fake_run), \
                 patch.dict("os.environ", {"TMPDIR": str(tmpdir)}):
                result = MOD.generate_via_rygel_cliproxyapi(
                    "test prompt", name="smoke", outdir=outdir, opaque=True,
                    size="2048x1152", quality="max", model="gpt-image-2.5-sunburst")

            self.assertTrue(result["ok"], result)
            self.assertTrue(Path(result["path"]).is_file())
            args = calls["ssh_args"]
            self.assertIn("-R", args)
            self.assertNotIn("unit-test-secret", " ".join(args))
            self.assertEqual(calls["stdin"], "unit-test-secret\n")
            remote_command = args[-1]
            self.assertIn("gpt-image-2.5-sunburst", remote_command)
            self.assertIn("--quality max", remote_command)
            self.assertIn("--api-key-stdin", remote_command)
    def test_remote_cli_mode_sends_sunburst_max_and_stdin_key_to_proxy(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            scratch = td / "scratch"
            scratch.mkdir()
            output = td / "output"
            prompt_file = td / "prompt.txt"
            prompt_file.write_text("test prompt", encoding="utf-8")
            image_bytes = io.BytesIO()
            pixels = random.Random(13).randbytes(128 * 72 * 3)
            Image.frombytes("RGB", (128, 72), pixels).save(image_bytes, format="PNG")
            seen = {}
            payload_bytes = image_bytes.getvalue()

            class Handler(BaseHTTPRequestHandler):
                def do_POST(self):
                    seen["path"] = self.path
                    seen["auth"] = self.headers.get("Authorization")
                    body = self.rfile.read(int(self.headers["Content-Length"]))
                    seen["payload"] = json.loads(body)
                    response = json.dumps({"data": [{"b64_json": base64.b64encode(payload_bytes).decode("ascii")}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(response)))
                    self.end_headers()
                    self.wfile.write(response)

                def log_message(self, *_args):
                    pass

            server = HTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                argv = ["rygel-imagegen.py", "--prompt-file", str(prompt_file),
                        "--name", "remote-smoke", "--outdir", str(output),
                        "--size", "2048x1152", "--quality", "max",
                        "--model", "gpt-image-2.5-sunburst", "--opaque",
                        "--backend", "cliproxyapi", "--api-base",
                        f"http://127.0.0.1:{server.server_port}/v1",
                        "--api-key-stdin", "--skip-local-image-validation", "--json-result"]
                with patch.object(MOD.sys, "argv", argv), \
                     patch.object(MOD.sys, "stdin", io.StringIO("stdin-only-secret")), \
                     patch.object(MOD, "verify_image", side_effect=AssertionError("remote should defer validation")), \
                     patch.dict("os.environ", {"TMPDIR": str(scratch)}):
                    self.assertEqual(MOD.main(), 0)
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()

            self.assertEqual(seen["auth"], "Bearer stdin-only-secret")
            self.assertEqual(seen["path"], "/v1/images/generations")
            self.assertEqual(seen["payload"]["model"], "gpt-image-2.5-sunburst")
            self.assertEqual(seen["payload"]["quality"], "max")
            self.assertEqual(seen["payload"]["size"], "2048x1152")
            self.assertTrue((output / "remote-smoke.png").is_file())
    def test_default_backend_falls_back_only_for_rate_limit(self):
        with patch.object(MOD, "generate_cliproxyapi", return_value={
                "ok": False, "error": "CLIProxyAPI HTTP 429: rate limit exceeded"}) as primary, \
             patch.object(MOD, "generate_via_rygel_cliproxyapi", return_value={
                "ok": True, "backend": "rygel-ssh-cliproxyapi", "path": "remote.png"}) as fallback:
            result = MOD.generate("prompt", name="unit", model="gpt-image-2.5-sunburst",
                                  quality="max", backend="cliproxyapi")
        self.assertTrue(result["ok"])
        self.assertEqual(result["backend"], "rygel-ssh-cliproxyapi")
        self.assertEqual(result["prior_errors"], ["CLIProxyAPI HTTP 429: rate limit exceeded"])
        primary.assert_called_once()
        fallback.assert_called_once()
        self.assertEqual(fallback.call_args.kwargs["model"], "gpt-image-2.5-sunburst")
        self.assertEqual(fallback.call_args.kwargs["quality"], "max")

    def test_default_backend_does_not_fallback_for_non_rate_errors(self):
        with patch.object(MOD, "generate_cliproxyapi", return_value={
                "ok": False, "error": "CLIProxyAPI HTTP 400: invalid prompt"}), \
             patch.object(MOD, "generate_via_rygel_cliproxyapi") as fallback:
            result = MOD.generate("prompt", backend="cliproxyapi")
        self.assertFalse(result["ok"])
        self.assertEqual(result["backend"], "cliproxyapi")
        fallback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
