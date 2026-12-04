"""End-to-end and unit tests for FF Linux Bridge GitHub Issues Transport (ff-win-github-comment-v5)."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class MockGitHubState:
    def __init__(self, repo: str, issue_number: int = 1, sender: str = "Ai-b0ss") -> None:
        self.repo = repo
        self.issue_number = issue_number
        self.sender = sender
        self.lock = threading.Lock()
        self.next_comment_id = 1001
        self.issue_body = (
            f'FF_GH_INBOX_V2 {{"device":"TEST-LINUX","generation":0}}\n'
            f"Persistent inbox for GitHub-only Linux transport."
        )
        self.comments: dict[int, dict] = {}
        self.etag_counter = 1

    def add_comment(self, body: str, user: str | None = None) -> dict:
        with self.lock:
            cid = self.next_comment_id
            self.next_comment_id += 1
            now = "2026-12-04T12:00:00Z"
            c = {
                "id": cid,
                "node_id": f"IC_mock_{cid}",
                "body": body,
                "user": {"login": user or self.sender},
                "created_at": now,
                "updated_at": now,
            }
            self.comments[cid] = c
            self.etag_counter += 1
            return dict(c)

    def patch_comment(self, cid: int, body: str) -> dict | None:
        with self.lock:
            if cid not in self.comments:
                return None
            self.comments[cid]["body"] = body
            self.comments[cid]["updated_at"] = "2026-12-04T12:00:01Z"
            self.etag_counter += 1
            return dict(self.comments[cid])

    def patch_issue(self, body: str) -> dict:
        with self.lock:
            self.issue_body = body
            self.etag_counter += 1
            return self.get_issue()

    def get_issue(self) -> dict:
        return {
            "number": self.issue_number,
            "state": "open",
            "title": "[FF-GH-INBOX] TEST-LINUX",
            "body": self.issue_body,
            "comments": len(self.comments),
        }


def _make_mock_github_handler(state: MockGitHubState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, status: int, obj: object, etag: str | None = None) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-RateLimit-Limit", "5000")
            self.send_header("X-RateLimit-Remaining", "4999")
            self.send_header("X-RateLimit-Used", "1")
            self.send_header("X-RateLimit-Reset", str(int(time.time()) + 3600))
            self.send_header("X-RateLimit-Resource", "core")
            if etag:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            base = f"/repos/{state.repo}"
            if path == f"{base}/issues/{state.issue_number}":
                self._send_json(200, state.get_issue(), etag=f'"issue-{state.etag_counter}"')
                return
            if path == f"{base}/issues/{state.issue_number}/comments":
                with state.lock:
                    items = [dict(v) for _, v in sorted(state.comments.items())]
                    etag = f'"comments-{state.etag_counter}"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                self._send_json(200, items, etag=etag)
                return
            if path.startswith(f"{base}/issues/comments/"):
                cid = int(path.rsplit("/", 1)[1])
                with state.lock:
                    c = state.comments.get(cid)
                    etag = f'"comment-{cid}-{state.etag_counter}"'
                if not c:
                    self._send_json(404, {"message": "Not Found"})
                    return
                self._send_json(200, dict(c), etag=etag)
                return
            self._send_json(404, {"message": f"Unhandled GET {path}"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            path = self.path.split("?", 1)[0]
            base = f"/repos/{state.repo}"
            if path == f"{base}/issues/{state.issue_number}/comments":
                c = state.add_comment(body.get("body", ""))
                self._send_json(201, c)
                return
            if path == "/graphql":
                query = body.get("query", "")
                if "nodes(ids:" in query:
                    ids = (body.get("variables") or {}).get("ids") or []
                    nodes = []
                    with state.lock:
                        for c in state.comments.values():
                            if c["node_id"] in ids:
                                nodes.append({"id": c["node_id"], "databaseId": c["id"], "body": c["body"]})
                    self._send_json(200, {"data": {"nodes": nodes, "rateLimit": {"cost": 1, "remaining": 4999, "resetAt": "2026-12-04T13:00:00Z"}}})
                    return
                self._send_json(200, {"data": {}})
                return
            self._send_json(404, {"message": f"Unhandled POST {path}"})

        def do_PATCH(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            path = self.path.split("?", 1)[0]
            base = f"/repos/{state.repo}"
            if path == f"{base}/issues/{state.issue_number}":
                self._send_json(200, state.patch_issue(body.get("body", "")))
                return
            if path.startswith(f"{base}/issues/comments/"):
                cid = int(path.rsplit("/", 1)[1])
                updated = state.patch_comment(cid, body.get("body", ""))
                if not updated:
                    self._send_json(404, {"message": "Not Found"})
                    return
                self._send_json(200, updated)
                return
            self._send_json(404, {"message": f"Unhandled PATCH {path}"})

    return Handler


class TestLinuxGitHubTransport(unittest.TestCase):
    def test_evidence_redaction(self):
        from github_transport.ff_linux_evidence import redact, scrub_text

        data = {"token": "ghp_123456789012345678901234", "ok": True, "nested": [{"api_key": "abc", "msg": "Bearer secret_token_value_123456"}]}
        out = redact(data)
        self.assertEqual(out["token"], "<redacted>")
        self.assertTrue(out["ok"])
        self.assertEqual(out["nested"][0]["api_key"], "<redacted>")
        self.assertIn("<redacted>", out["nested"][0]["msg"])
        self.assertNotIn("secret_token_value_123456", out["nested"][0]["msg"])
        self.assertIn("<redacted>", scrub_text("ghp_abcdefghijklmnopqrstuvwxyz123456"))

    def test_end_to_end_github_comment_roundtrip_and_singleton(self):
        repo_root = Path(__file__).resolve().parent.parent
        rpc_port = _free_port()
        gh_port = _free_port()
        state = MockGitHubState("Ai-b0ss/linux-bridge-test", issue_number=1)
        gh_server = ThreadingHTTPServer(("127.0.0.1", gh_port), _make_mock_github_handler(state))
        gh_thread = threading.Thread(target=gh_server.serve_forever, daemon=True)
        gh_thread.start()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            secret_file = tmp_path / "rpc-secret.txt"
            secret_file.write_text("test-linux-bridge-secret-1234567890abcdef\n", encoding="utf-8")
            gh_home = tmp_path / "github-transport"
            gh_home.mkdir(parents=True, exist_ok=True)
            cfg = {
                "schema": "ff-win-github-transport-config-v2",
                "repository": "Ai-b0ss/linux-bridge-test",
                "inbox_issue": 1,
                "device": "TEST-LINUX",
                "allowed_senders": ["Ai-b0ss"],
                "branch": "main",
                "results_branch": "ff-transport-results",
                "rotation_comments": 1000,
                "rpc_url": f"http://127.0.0.1:{rpc_port}/rpc",
                "rpc_secret_file": str(secret_file),
            }
            cfg_path = gh_home / "github_transport_config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

            env = dict(os.environ)
            env.update({
                "PYTHONPATH": str(repo_root),
                "FF_BRIDGE_ROOT": str(tmp_path),
                "FF_GH_HOME": str(gh_home),
                "FF_RPC_SECRET_FILE": str(secret_file),
                "FF_V3_RPC_URL": f"http://127.0.0.1:{rpc_port}/rpc",
                "FF_GH_POLL_SECONDS": "0.15",
                "FF_TRANSPORT_TEST_MODE": "isolated-fault-test",
                "FF_GH_API_HOST": f"127.0.0.1:{gh_port}",
                "FF_GH_API_SCHEME": "http",
                "GH_TOKEN": "ghp_testtoken12345678901234567890",
            })

            bridge_proc = subprocess.Popen(
                [sys.executable, "-m", "ff_linux_bridge.server", "--port", str(rpc_port), "--secret-file", str(secret_file), "--device", "TEST-LINUX"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            daemon_proc = None
            try:
                # Wait for bridge /health
                import urllib.request
                for _ in range(50):
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{rpc_port}/health", timeout=1) as r:
                            if r.status == 200:
                                break
                    except Exception:
                        time.sleep(0.1)
                else:
                    self.fail("ff_linux_bridge.server did not become healthy")

                daemon_proc = subprocess.Popen(
                    [sys.executable, "-m", "github_transport.ff_linux_github_comment_daemon"],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                # Wait for daemon health file
                health_path = gh_home / "comment_transport_health.json"
                for _ in range(60):
                    if health_path.exists():
                        break
                    time.sleep(0.1)
                self.assertTrue(health_path.exists(), "Daemon health file not created")

                # Verify singleton lock blocks second instance
                dup = subprocess.run(
                    [sys.executable, "-m", "github_transport.ff_linux_github_comment_daemon"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertNotEqual(dup.returncode, 0)
                self.assertIn("FF_GITHUB_COMMENT_ALREADY_RUNNING", dup.stderr + dup.stdout)

                # Dispatch ping via ff_linux_github_client
                cp_ping = subprocess.run(
                    [sys.executable, "-m", "github_transport.ff_linux_github_client", "--config", str(cfg_path), "--op", "ping", "--args", "{}"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(cp_ping.returncode, 0, msg=f"ping failed: {cp_ping.stderr}")
                ping_row = json.loads(cp_ping.stdout)
                self.assertEqual(ping_row["result"]["schema"], "ff-win-github-comment-result-v5")
                self.assertEqual(ping_row["result"]["http_status"], 200)
                self.assertEqual(ping_row["result"]["outcome"], "PASS")
                self.assertTrue(ping_row["result"]["result"]["ok"])

                # Dispatch run_command via ff_linux_github_client
                cp_cmd = subprocess.run(
                    [sys.executable, "-m", "github_transport.ff_linux_github_client", "--config", str(cfg_path), "--op", "run_shell", "--args", json.dumps({"command": "echo linux-gh-ok"})],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(cp_cmd.returncode, 0, msg=f"run_command failed: {cp_cmd.stderr}")
                cmd_row = json.loads(cp_cmd.stdout)
                self.assertEqual(cmd_row["result"]["outcome"], "PASS")
                self.assertTrue(cmd_row["result"]["result"]["ok"])
                self.assertIn("linux-gh-ok", cmd_row["result"]["result"]["result"]["stdout"])
            finally:
                for proc in (daemon_proc, bridge_proc):
                    if proc is not None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                gh_server.shutdown()
                gh_server.server_close()


if __name__ == "__main__":
    unittest.main()
