"""
Client for computer-use-linux (desktop control over MCP).

Runs `computer-use-linux mcp` as a child process and speaks MCP JSON-RPC
over stdio. One process is shared for the whole NOVA session.

Used for things GNOME Wayland does not let ordinary apps do themselves:
screenshots, listing/focusing windows, sending keys, reading the
accessibility tree.
"""

import json
import logging
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_BIN_CANDIDATES = [
    os.environ.get("NOVA_CUL_BIN", ""),
    str(Path.home() / ".local/share/nova/bin/computer-use-linux"),
    shutil.which("computer-use-linux") or "",
]


class CULError(RuntimeError):
    """A desktop tool call failed or the tool is unavailable."""


class CULClient:
    """Minimal MCP stdio client for computer-use-linux."""

    def __init__(self, binary: Optional[str] = None, timeout: float = 30.0):
        self.binary = binary or next((b for b in _BIN_CANDIDATES if b and Path(b).exists()), "")
        self.timeout = timeout
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._next_id = 1

    def available(self) -> bool:
        """True when the binary is installed."""
        return bool(self.binary)

    def _start(self) -> None:
        if self._proc and self._proc.poll() is None:
            return
        if not self.binary:
            raise CULError("computer-use-linux is not installed")
        self._proc = subprocess.Popen(
            [self.binary, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1,
        )
        self._request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "nova", "version": "1.0"},
        })
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        logger.info("✅ computer-use-linux MCP session started")

    def _send(self, msg: dict) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()

    def _request(self, method: str, params: dict) -> dict:
        rid = self._next_id
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        assert self._proc and self._proc.stdout
        result: dict = {}
        done = threading.Event()

        def _read():
            for line in self._proc.stdout:
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("id") == rid:
                    result.update(msg)
                    break
            done.set()

        reader = threading.Thread(target=_read, daemon=True)
        reader.start()
        if not done.wait(self.timeout):
            self.close()
            raise CULError(f"{method} timed out after {self.timeout:.0f}s")
        if "error" in result:
            raise CULError(str(result["error"].get("message", result["error"])))
        return result.get("result", {})

    def call(self, tool: str, args: Optional[dict] = None) -> dict:
        """Call one tool. Returns {'data': parsed JSON or text, 'images': [base64...]}."""
        with self._lock:
            self._start()
            res = self._request("tools/call", {"name": tool, "arguments": args or {}})
        texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        images = [c.get("data", "") for c in res.get("content", []) if c.get("type") == "image"]
        data: Any = res.get("structuredContent")
        if data is None and texts:
            try:
                data = json.loads(texts[0])
            except json.JSONDecodeError:
                data = texts[0]
        if res.get("isError"):
            raise CULError(texts[0] if texts else f"{tool} failed")
        return {"data": data, "images": images, "text": "\n".join(texts)}

    def close(self) -> None:
        """Stop the child process."""
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None


_client: Optional[CULClient] = None


def client() -> CULClient:
    """Shared client for the session."""
    global _client
    if _client is None:
        _client = CULClient()
    return _client


def try_call(tool: str, args: Optional[dict] = None) -> Optional[dict]:
    """Like CULClient.call but logs and returns None on any failure."""
    try:
        return client().call(tool, args)
    except Exception as e:
        logger.warning(f"⚠️  desktop tool {tool} failed: {e}")
        return None


if __name__ == "__main__":
    r = client().call("doctor")
    print(json.dumps(r["data"].get("readiness", r["data"]) if isinstance(r["data"], dict) else r["data"], indent=2)[:1500])
