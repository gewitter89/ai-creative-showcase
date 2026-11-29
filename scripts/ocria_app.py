#!/usr/bin/env python3
"""Local-only zero-dependency HTTP server & JSON API for OCRia-nano-1 MVP (0 UAH)."""
from __future__ import annotations

import argparse
import base64
import functools
import http.server
import json
import re
import socketserver
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

from ocria_parser import (
    ALLOWED_BACKENDS,
    ALLOWED_EXTENSIONS,
    MAX_FILE_BYTES,
    generate_sample_invoice_png,
    get_runtime_status,
    parse_document,
    sanitize_stem,
    save_parse_artifacts,
)

SAFE_EXPORT_RE = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9._-]{1,140}\.(md|json|csv|png)$')
MAX_JSON_BODY_BYTES = 28 * 1024 * 1024  # Allows ~20MB file as base64 + JSON envelope

_EXPORT_CONTENT_TYPES = {
    '.md': 'text/markdown; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.csv': 'text/csv; charset=utf-8',
    '.png': 'image/png',
}


def resolve_export_asset(exports_dir: Path, req_path: str) -> tuple[Path, str] | None:
    """Resolve /exports/<filename> strictly inside exports_dir for allowlisted extensions."""
    parsed = urlparse(req_path)
    raw = unquote(parsed.path)
    if not raw.startswith('/exports/'):
        return None
    name = raw[len('/exports/'):]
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


def list_parse_history(exports_dir: Path, limit: int = 20) -> list[dict[str, Any]]:
    """Return recent saved parse summaries ordered newest-first."""
    if not exports_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    json_files = sorted(exports_dir.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
    for meta_file in json_files[:limit]:
        try:
            obj = json.loads(meta_file.read_text(encoding='utf-8'))
            if not isinstance(obj, dict) or 'source_name' not in obj:
                continue
            records.append({
                'source_name': obj.get('source_name'),
                'backend': obj.get('backend'),
                'elapsed_ms': obj.get('elapsed_ms'),
                'total_pages': obj.get('total_pages'),
                'table_count': obj.get('table_count'),
                'avg_confidence': obj.get('avg_confidence'),
                'artifacts': obj.get('artifacts', {}),
            })
        except (json.JSONDecodeError, OSError):
            continue
    return records


class OcriaHTTPHandler(http.server.BaseHTTPRequestHandler):
    """Local HTTP handler serving docparse.html, /api/* endpoints, and /exports/* assets."""

    server_version = 'OCRiaNanoMVP/1.0'

    def __init__(
        self,
        *args: Any,
        repo_root: Path,
        exports_dir: Path,
        uploads_dir: Path,
        parser_factory: Callable[..., Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self.repo_root = repo_root
        self.exports_dir = exports_dir
        self.uploads_dir = uploads_dir
        self.parser_factory = parser_factory
        super().__init__(*args, **kwargs)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get('Content-Length') or 0)
        if length <= 0 or length > MAX_JSON_BODY_BYTES:
            raise ValueError('Invalid JSON body length')
        raw = self.rfile.read(length)
        obj = json.loads(raw.decode('utf-8'))
        if not isinstance(obj, dict):
            raise ValueError('JSON body must be an object')
        return obj

    def _run_and_save(
        self,
        file_path: Path,
        *,
        backend: str,
        dpi: float,
        keep_headers_footers: bool,
        max_pages: int | None,
    ) -> dict[str, Any]:
        res = parse_document(
            file_path,
            backend=backend,
            dpi=dpi,
            keep_headers_footers=keep_headers_footers,
            max_pages=max_pages,
            allowed_root=self.uploads_dir,
            parser_factory=self.parser_factory,
        )
        run_id = uuid.uuid4().hex[:8]
        artifacts = save_parse_artifacts(res, self.exports_dir, run_id=run_id)
        payload = res.to_dict()
        payload['ok'] = True
        payload['artifacts'] = artifacts
        return payload

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        if path in ('/', '/docparse.html'):
            html_file = (self.repo_root / 'docparse.html').resolve()
            if not html_file.is_file():
                self._send_json(404, {'ok': False, 'error': 'docparse.html not found'})
                return
            data = html_file.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'SAMEORIGIN')
            self.end_headers()
            self.wfile.write(data)
            return

        if path == '/api/health':
            self._send_json(200, {
                'ok': True,
                'runtime': get_runtime_status(),
                'allowed_extensions': sorted(ALLOWED_EXTENSIONS),
                'allowed_backends': sorted(ALLOWED_BACKENDS),
                'max_file_bytes': MAX_FILE_BYTES,
            })
            return

        if path == '/api/history':
            self._send_json(200, {
                'ok': True,
                'items': list_parse_history(self.exports_dir),
            })
            return

        if path.startswith('/exports/'):
            resolved = resolve_export_asset(self.exports_dir, path)
            if not resolved:
                self._send_json(404, {'ok': False, 'error': 'Export artifact not found'})
                return
            target, ctype = resolved
            data = target.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(data)
            return

        self._send_json(404, {'ok': False, 'error': 'Not found'})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        if path == '/api/sample':
            try:
                body = self._read_json_body() if int(self.headers.get('Content-Length') or 0) > 0 else {}
                backend = str(body.get('backend', 'ocria-nano')).strip()
                dpi = float(body.get('dpi', 200.0))
                keep_hf = bool(body.get('keep_headers_footers', True))
                self.uploads_dir.mkdir(parents=True, exist_ok=True)
                sample_path = self.uploads_dir / f'sample_invoice_{uuid.uuid4().hex[:6]}.png'
                generate_sample_invoice_png(sample_path)
                payload = self._run_and_save(
                    sample_path,
                    backend=backend,
                    dpi=dpi,
                    keep_headers_footers=keep_hf,
                    max_pages=1,
                )
                self._send_json(200, payload)
            except Exception as exc:
                self._send_json(400, {'ok': False, 'error': str(exc)})
            return

        if path == '/api/parse':
            try:
                body = self._read_json_body()
                raw_name = str(body.get('filename') or '').strip()
                b64_data = str(body.get('content_base64') or '').strip()
                if not raw_name or not b64_data:
                    raise ValueError('filename and content_base64 are required')
                ext = Path(raw_name).suffix.lower()
                if ext not in ALLOWED_EXTENSIONS:
                    raise ValueError(f'Unsupported extension {ext!r}')
                if ',' in b64_data and b64_data.startswith('data:'):
                    b64_data = b64_data.split(',', 1)[1]
                raw_bytes = base64.b64decode(b64_data, validate=True)
                if not raw_bytes or len(raw_bytes) > MAX_FILE_BYTES:
                    raise ValueError(f'File size must be between 1 and {MAX_FILE_BYTES} bytes')

                backend = str(body.get('backend', 'ocria-nano')).strip()
                dpi = float(body.get('dpi', 200.0))
                keep_hf = bool(body.get('keep_headers_footers', True))
                max_pages_raw = body.get('max_pages')
                max_pages = int(max_pages_raw) if max_pages_raw is not None else None

                self.uploads_dir.mkdir(parents=True, exist_ok=True)
                safe_name = f'{sanitize_stem(raw_name)}_{uuid.uuid4().hex[:6]}{ext}'
                target = (self.uploads_dir / safe_name).resolve()
                if not target.is_relative_to(self.uploads_dir.resolve()):
                    raise ValueError('Unsafe upload path')
                target.write_bytes(raw_bytes)

                payload = self._run_and_save(
                    target,
                    backend=backend,
                    dpi=dpi,
                    keep_headers_footers=keep_hf,
                    max_pages=max_pages,
                )
                self._send_json(200, payload)
            except Exception as exc:
                self._send_json(400, {'ok': False, 'error': str(exc)})
            return

        self._send_json(404, {'ok': False, 'error': 'Not found'})

    def log_message(self, format: str, *args: Any) -> None:  # pragma: no cover
        return


class ReusableThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(
    host: str = '127.0.0.1',
    port: int = 8772,
    *,
    repo_root: Path | None = None,
    exports_dir: Path | None = None,
    uploads_dir: Path | None = None,
    parser_factory: Callable[..., Any] | None = None,
) -> ReusableThreadingHTTPServer:
    root = (repo_root or Path(__file__).resolve().parents[1]).resolve()
    exp = (exports_dir or (root / 'exports')).resolve()
    upl = (uploads_dir or (root / 'uploads')).resolve()
    exp.mkdir(parents=True, exist_ok=True)
    upl.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(
        OcriaHTTPHandler,
        repo_root=root,
        exports_dir=exp,
        uploads_dir=upl,
        parser_factory=parser_factory,
    )
    return ReusableThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='OCRia-nano-1 Local HTTP Server')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8772)
    parser.add_argument('--exports-dir', default=None)
    parser.add_argument('--uploads-dir', default=None)
    args = parser.parse_args(argv)

    srv = create_server(
        args.host,
        args.port,
        exports_dir=Path(args.exports_dir) if args.exports_dir else None,
        uploads_dir=Path(args.uploads_dir) if args.uploads_dir else None,
    )
    print(f'OCRia-nano-1 MVP listening on http://{args.host}:{args.port}')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(main())
