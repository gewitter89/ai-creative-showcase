#!/usr/bin/env python3
"""Allowlisted static HTTP server for NAUM AI Creative Studio storefront on VPS."""
from __future__ import annotations

import argparse
import functools
import http.server
import os
import re
import socketserver
import stat
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import unquote, urlparse

PUBLIC_FILES = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/index.html': ('index.html', 'text/html; charset=utf-8'),
    '/app.js': ('app.js', 'application/javascript; charset=utf-8'),
    '/styles.css': ('styles.css', 'text/css; charset=utf-8'),
    '/catalog.json': ('catalog.json', 'application/json; charset=utf-8'),
}
ASSET_PREVIEW_RE = re.compile(r'^/assets/(newyear|photoshop|3d)/([a-z0-9][a-z0-9-]{2,40})/preview\.webp$')


def public_spec(request_target: str) -> tuple[str, str, int] | None:
    """Map only canonical public URL paths to bounded files."""
    try:
        if len(request_target) > 2048:
            return None
        parsed = urlparse(request_target)
        if parsed.scheme or parsed.netloc:
            return None
        raw_path = unquote(parsed.path, errors='strict')
    except (ValueError, UnicodeError):
        return None
    if raw_path == '/studio':
        raw_path = '/'
    elif raw_path.startswith('/studio/'):
        raw_path = raw_path[len('/studio'):]
    if raw_path in PUBLIC_FILES:
        rel, ctype = PUBLIC_FILES[raw_path]
        return rel, ctype, 1024 * 1024
    m = ASSET_PREVIEW_RE.fullmatch(raw_path)
    if m:
        category, item_id = m.groups()
        return f'assets/{category}/{item_id}/preview.webp', 'image/webp', 4 * 1024 * 1024
    return None


def read_public_target(repo_root: Path, request_target: str) -> tuple[bytes, str] | None:
    """Read through anchored descriptors, without following links at any component.

    The configured repository root and its ancestors must be operator-controlled.
    This is not isolation against a malicious writer with the same service UID.
    """
    spec = public_spec(request_target)
    if spec is None:
        return None
    rel, ctype, limit = spec
    parts = Path(rel).parts
    try:
        with ExitStack() as stack:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            fd = os.open(repo_root, flags)
            stack.callback(os.close, fd)
            for part in parts[:-1]:
                fd = os.open(part, flags, dir_fd=fd)
                stack.callback(os.close, fd)
            file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
            with os.fdopen(file_fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or not 0 < before.st_size <= limit:
                    return None
                data = stream.read(limit + 1)
                after = os.fstat(stream.fileno())
                identity = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink)
                if len(data) != before.st_size or identity(before) != identity(after):
                    return None
                if ctype == 'image/webp' and not (data[:4] == b'RIFF' and data[8:12] == b'WEBP'):
                    return None
                return data, ctype
    except (OSError, ValueError):
        return None


def resolve_public_target(repo_root: Path, request_target: str) -> tuple[Path, str] | None:
    """Compatibility lookup only; HTTP must consume read_public_target bytes."""
    spec = public_spec(request_target)
    if spec is None or read_public_target(repo_root, request_target) is None:
        return None
    return repo_root / spec[0], spec[1]


class StorefrontHandler(http.server.BaseHTTPRequestHandler):
    """Minimal allowlisted read-only HTTP handler for the commercial storefront."""

    server_version = 'NaumStorefront/1.0'

    def __init__(self, *args, repo_root: Path, **kwargs) -> None:
        self.repo_root = repo_root
        super().__init__(*args, **kwargs)

    def _serve(self, head_only: bool = False) -> None:
        resolved = read_public_target(self.repo_root, self.path)
        if resolved is None:
            body = b'Not Found\n'
            self.send_response(404)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
            return

        data, ctype = resolved
        try:
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'SAMEORIGIN')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Cache-Control', 'public, max-age=300')
            self.end_headers()
            if not head_only:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_GET(self) -> None:
        self._serve(head_only=False)

    def do_HEAD(self) -> None:
        self._serve(head_only=True)

    def log_message(self, format: str, *args) -> None:
        return


class ReusableThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(repo_root: Path, host: str = '127.0.0.1', port: int = 8090) -> ReusableThreadingHTTPServer:
    """Create a configured storefront HTTP server instance."""
    handler = functools.partial(StorefrontHandler, repo_root=repo_root.resolve())
    return ReusableThreadingHTTPServer((host, port), handler)


def main() -> None:
    ap = argparse.ArgumentParser(description='Serve NAUM AI Creative Studio storefront from VPS')
    ap.add_argument('--repo', default=os.environ.get('STUDIO_REPO', '/opt/ai-creative-showcase'))
    ap.add_argument('--host', default=os.environ.get('STUDIO_WEB_HOST', '127.0.0.1'))
    ap.add_argument('--port', type=int, default=int(os.environ.get('STUDIO_WEB_PORT', '8090')))
    args = ap.parse_args()

    srv = create_server(Path(args.repo), host=args.host, port=args.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()
