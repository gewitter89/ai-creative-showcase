#!/usr/bin/env python3
"""Local-only zero-dependency HTTP server & JSON API for Privacy Eraser MVP (0 UAH)."""
from __future__ import annotations

import argparse
import functools
import http.server
import json
from pathlib import Path
import socketserver
import threading
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from privacy_eraser import (
    DEFAULT_EXPORTS_DIR,
    DEFAULT_REGISTRY_PATH,
    DEFAULT_STATE_DIR,
    SAFE_EXPORT_RE,
    VERSION,
    PrivacyEraserError,
    add_custom_broker,
    get_jurisdictions,
    get_status,
    load_bundled_registry,
    load_state,
    mark_sent,
    prepare_forms,
    prepare_letters,
    process_reply,
    run_chase,
    save_state,
    search_brokers,
    seed_demo_workspace,
    set_profile,
    skip_brokers,
    teach_rule,
    handle_form_demands_id,
)

MAX_JSON_BODY_BYTES = 1 * 1024 * 1024

_EXPORT_CONTENT_TYPES = {
    ".eml": "message/rfc822; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


def resolve_export_asset(exports_dir: Path, req_path: str) -> tuple[Path, str] | None:
    """Resolve /exports/<filename> strictly inside exports_dir for allowlisted files."""
    parsed = urlparse(req_path)
    raw = unquote(parsed.path)
    if not raw.startswith("/exports/"):
        return None
    name = raw[len("/exports/"):]
    if not SAFE_EXPORT_RE.fullmatch(name):
        return None
    root = exports_dir.resolve()
    target = (root / name).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return None
    ctype = _EXPORT_CONTENT_TYPES.get(target.suffix.lower())
    if not ctype:
        return None
    return target, ctype


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class PrivacyEraserHTTPHandler(http.server.BaseHTTPRequestHandler):
    """Local HTTP handler serving privacy-eraser.html, /api/*, and /exports/*."""

    server_version = f"PrivacyEraserMVP/{VERSION}"

    def __init__(
        self,
        *args: Any,
        repo_root: Path,
        state_dir: Path,
        exports_dir: Path,
        registry_path: Path,
        state_lock: threading.Lock,
        **kwargs: Any,
    ) -> None:
        self.repo_root = repo_root
        self.state_dir = state_dir
        self.exports_dir = exports_dir
        self.registry_path = registry_path
        self.state_lock = state_lock
        super().__init__(*args, **kwargs)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_bytes(self, status: int, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length") or "0"
        length = int(raw_len)
        if length <= 0 or length > MAX_JSON_BODY_BYTES:
            raise PrivacyEraserError("Invalid JSON request body size.")
        raw = self.rfile.read(length)
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict):
            raise PrivacyEraserError("JSON body must be an object.")
        return obj

    def _load_ready_state(self) -> dict[str, Any]:
        state = load_state(self.state_dir)
        if not state["brokers"] and self.registry_path.exists():
            load_bundled_registry(state, registry_path=self.registry_path)
            save_state(state, self.state_dir)
        return state

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/privacy-eraser.html"):
            html_file = self.repo_root / "privacy-eraser.html"
            if not html_file.is_file():
                self._send_json(404, {"error": "UI file missing."})
                return
            self._send_bytes(200, html_file.read_bytes(), "text/html; charset=utf-8")
            return

        if path.startswith("/exports/"):
            resolved = resolve_export_asset(self.exports_dir, path)
            if not resolved:
                self._send_json(404, {"error": "Export asset not found."})
                return
            target, ctype = resolved
            self._send_bytes(200, target.read_bytes(), ctype)
            return

        if path == "/api/health":
            with self.state_lock:
                state = self._load_ready_state()
                st = get_status(state)
            self._send_json(
                200,
                {
                    "ok": True,
                    "version": VERSION,
                    "local_only": True,
                    "cost_uah": 0,
                    "license": st["license"],
                    "brokers_known": st["brokers_known"],
                },
            )
            return

        if path == "/api/jurisdictions":
            self._send_json(200, {"jurisdictions": get_jurisdictions()})
            return

        if path == "/api/status":
            with self.state_lock:
                state = self._load_ready_state()
                self._send_json(200, get_status(state))
            return

        if path == "/api/brokers":
            qs = parse_qs(parsed.query)
            query = (qs.get("q") or [""])[0]
            kind = (qs.get("kind") or ["all"])[0]
            channel = (qs.get("channel") or ["all"])[0]
            try:
                limit = max(1, min(200, int((qs.get("limit") or ["50"])[0])))
            except ValueError:
                limit = 50
            with self.state_lock:
                state = self._load_ready_state()
                items = search_brokers(state, query=query, kind=kind, channel=channel, limit=limit)
            self._send_json(200, {"brokers": items, "count": len(items)})
            return

        if path == "/api/requests":
            with self.state_lock:
                state = self._load_ready_state()
                reqs = list(state["requests"].values())
                mail = list(state.get("mail", []))
            self._send_json(200, {"requests": list(reversed(reqs)), "followups": list(reversed(mail))})
            return

        self._send_json(404, {"error": "Endpoint not found."})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json_body() if self.headers.get("Content-Length") else {}
        except (ValueError, json.JSONDecodeError, PrivacyEraserError) as exc:
            self._send_json(400, {"error": str(exc)})
            return

        try:
            with self.state_lock:
                state = self._load_ready_state()
                out = self._dispatch_post(path, body, state)
                if out is None:
                    self._send_json(404, {"error": "Endpoint not found."})
                    return
                save_state(state, self.state_dir)
                self._send_json(200, out)
        except PrivacyEraserError as exc:
            self._send_json(400, {"error": str(exc)})

    def _dispatch_post(self, path: str, body: dict[str, Any], state: dict[str, Any]) -> dict[str, Any] | None:
        if path == "/api/profile":
            profile = set_profile(
                state,
                name=str(body.get("name", "")),
                email=str(body.get("email", "")),
                place=str(body.get("place", "")),
                city=str(body.get("city", "")),
                region=str(body.get("region", "")),
                country=str(body.get("country", "")),
                email2=str(body.get("email2", "")),
            )
            return {"profile": profile, "status": get_status(state)}

        if path == "/api/demo":
            return seed_demo_workspace(
                state,
                exports_dir=self.exports_dir,
                registry_path=self.registry_path,
            )

        if path == "/api/brokers/add":
            added = add_custom_broker(
                state,
                name=str(body.get("name", "")),
                email=str(body.get("email", "")),
                website=str(body.get("website", "")),
                rights_url=str(body.get("rights_url", "")),
            )
            return {"added": added}

        if path == "/api/brokers/skip":
            return skip_brokers(
                state,
                match=str(body.get("match", "")),
                undo=bool(body.get("undo", False)),
            )

        if path == "/api/letters":
            limit = max(1, min(100, int(body.get("limit", 10))))
            match = str(body.get("match", ""))
            platform_mode = str(body.get("platform_mode", "keep_account"))
            if platform_mode not in ("keep_account", "delete_all"):
                platform_mode = "keep_account"
            created = prepare_letters(
                state,
                limit=limit,
                match=match,
                platform_mode=platform_mode,
                exports_dir=self.exports_dir,
            )
            return {"written": len(created), "letters": created}

        if path == "/api/forms":
            limit = max(1, min(100, int(body.get("limit", 10))))
            match = str(body.get("match", ""))
            created = prepare_forms(state, limit=limit, match=match)
            return {"written": len(created), "forms": created}

        if path == "/api/mark-sent":
            refs = body.get("refs", "all")
            done = mark_sent(state, refs)
            return {"marked_sent": done, "status": get_status(state)}

        if path == "/api/reply":
            return process_reply(
                state,
                ref=str(body.get("ref", "")),
                text=str(body.get("text", "")),
                exports_dir=self.exports_dir,
            )

        if path == "/api/teach":
            return teach_rule(
                state,
                kind=str(body.get("kind", "")),
                phrase=str(body.get("phrase", "")),
            )

        if path == "/api/noid":
            return handle_form_demands_id(
                state,
                ref=str(body.get("ref", "")),
                exports_dir=self.exports_dir,
            )

        if path == "/api/chase":
            return run_chase(state, exports_dir=self.exports_dir)

        return None


def make_server(
    host: str = "127.0.0.1",
    port: int = 8773,
    *,
    repo_root: Path | None = None,
    state_dir: Path | None = None,
    exports_dir: Path | None = None,
    registry_path: Path | None = None,
) -> ThreadingHTTPServer:
    root = (repo_root or Path(__file__).resolve().parent.parent).resolve()
    handler = functools.partial(
        PrivacyEraserHTTPHandler,
        repo_root=root,
        state_dir=(state_dir or DEFAULT_STATE_DIR).resolve(),
        exports_dir=(exports_dir or DEFAULT_EXPORTS_DIR).resolve(),
        registry_path=(registry_path or DEFAULT_REGISTRY_PATH).resolve(),
        state_lock=threading.Lock(),
    )
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Privacy Eraser Local Web UI Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8773)
    args = parser.parse_args(argv)
    server = make_server(host=args.host, port=args.port)
    print(f"Privacy Eraser MVP listening on http://{args.host}:{args.port} (local-only, 0 UAH)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
