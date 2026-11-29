import base64
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import ocria_app
import ocria_parser


def _http_json(url: str, method: str = 'GET', payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    headers = {'Content-Type': 'application/json'} if payload is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode('utf-8'))


def _fake_parser_factory(**kwargs):
    class _FakeParser:
        def parse(self, path: str):
            row1 = [SimpleNamespace(text='Item'), SimpleNamespace(text='Price')]
            row2 = [SimpleNamespace(text='Audit'), SimpleNamespace(text='150.00 UAH')]
            blk_head = SimpleNamespace(
                kind='heading',
                text='INVOICE #INV-2026-42',
                level=1,
                bbox=SimpleNamespace(x=10, y=10, width=100, height=12),
                rows=None,
            )
            blk_tbl = SimpleNamespace(
                kind='merged_table',
                text=None,
                level=None,
                bbox=SimpleNamespace(x=10, y=30, width=200, height=60),
                rows=[row1, row2],
            )
            item1 = SimpleNamespace(
                text='INVOICE #INV-2026-42',
                confidence=0.98,
                x=10,
                y=10,
                width=100,
                height=12,
                words=['INVOICE', '#INV-2026-42'],
            )
            item2 = SimpleNamespace(
                text='Low scan blur',
                confidence=0.61,
                x=10,
                y=100,
                width=80,
                height=10,
                words=['Low', 'scan', 'blur'],
            )
            page1 = SimpleNamespace(
                page_num=1,
                width=595.0,
                height=842.0,
                text='INVOICE #INV-2026-42\nAudit 150.00 UAH\nEmail: billing@naum.local',
                markdown='# INVOICE #INV-2026-42\n\n| Item | Price |\n|---|---|\n| Audit | 150.00 UAH |',
                blocks=[blk_head, blk_tbl],
                text_items=[item1, item2],
            )
            return SimpleNamespace(
                num_pages=1,
                total_pages=1,
                text=page1.markdown,
                pages=[page1],
                _captured_kwargs=kwargs,
            )

    return _FakeParser()


def test_sanitize_and_validate_document_path(tmp_path: Path) -> None:
    assert ocria_parser.sanitize_stem('../../evil name!!.pdf') == 'evil_name'
    assert ocria_parser.sanitize_stem('...') == 'document'

    doc = tmp_path / 'sample.png'
    doc.write_bytes(b'\x89PNG\r\n\x1a\n1234')
    assert ocria_parser.validate_document_path(doc, allowed_root=tmp_path) == doc.resolve()

    bad_ext = tmp_path / 'script.exe'
    bad_ext.write_bytes(b'MZ')
    with pytest.raises(ValueError, match='Unsupported file extension'):
        ocria_parser.validate_document_path(bad_ext)

    empty = tmp_path / 'empty.pdf'
    empty.write_bytes(b'')
    with pytest.raises(ValueError, match='empty'):
        ocria_parser.validate_document_path(empty)

    with pytest.raises(ValueError, match='size limit'):
        ocria_parser.validate_document_path(doc, max_bytes=4)

    outside = tmp_path.parent / f'outside_{tmp_path.name}.txt'
    outside.write_text('hello', encoding='utf-8')
    try:
        with pytest.raises(ValueError, match='escapes allowed root'):
            ocria_parser.validate_document_path(outside, allowed_root=tmp_path)
    finally:
        outside.unlink(missing_ok=True)


def test_extract_structured_fields_ignores_markdown_heading_hashes() -> None:
    text = (
        '# INVOICE #NAUM-2026-1130\n'
        '# Client: Kyiv Studio\n'
        'Date: 2026-11-30 and 30.11.2026\n'
        'Total: 1490.00 UAH | Bonus: $25.00\n'
        'IBAN: UA213223130000026007233566001\n'
        'Contact: test@naum.local https://naum.example/doc\n'
    )
    fields = ocria_parser.extract_structured_fields(text)
    assert fields['doc_numbers'] == ['NAUM-2026-1130']
    assert '2026-11-30' in fields['dates']
    assert '30.11.2026' in fields['dates']
    assert any('1490.00 UAH' in a for a in fields['amounts'])
    assert fields['emails'] == ['test@naum.local']
    assert fields['urls'] == ['https://naum.example/doc']
    assert fields['ibans_masked'] == ['UA21...6001']


def test_parse_document_mocked_and_save_artifacts(tmp_path: Path) -> None:
    sample = ocria_parser.generate_sample_invoice_png(tmp_path / 'in.png')
    res = ocria_parser.parse_document(
        sample,
        backend='ocria-nano',
        dpi=200,
        keep_headers_footers=True,
        parser_factory=_fake_parser_factory,
    )
    assert res.source_name == 'in.png'
    assert res.backend == 'ocria-nano'
    assert res.total_pages == 1
    assert res.table_count == 1
    assert res.block_counts == {'heading': 1, 'merged_table': 1}
    assert res.avg_confidence == pytest.approx(0.795, abs=1e-4)
    assert res.low_confidence_lines == 1
    assert 'Item,Price\nAudit,150.00 UAH\n' == res.pages[0].tables[0].csv_text
    assert res.extracted_fields['doc_numbers'] == ['INV-2026-42']

    artifacts = ocria_parser.save_parse_artifacts(res, tmp_path / 'out', run_id='run1')
    assert (tmp_path / 'out' / artifacts['markdown_file']).is_file()
    assert (tmp_path / 'out' / artifacts['json_file']).is_file()
    assert len(artifacts['csv_files']) == 1
    csv_file = tmp_path / 'out' / artifacts['csv_files'][0]
    assert 'Audit,150.00 UAH' in csv_file.read_text(encoding='utf-8')


def test_parse_document_invalid_args(tmp_path: Path) -> None:
    doc = tmp_path / 'a.txt'
    doc.write_text('hello', encoding='utf-8')
    with pytest.raises(ValueError, match='Unsupported backend'):
        ocria_parser.parse_document(doc, backend='unknown')
    with pytest.raises(ValueError, match='dpi'):
        ocria_parser.parse_document(doc, dpi=40)


def test_real_ocria_nano_cpu_inference(tmp_path: Path) -> None:
    rt = ocria_parser.get_runtime_status()
    if not (rt['liteparse_installed'] and rt['ocria_nano_installed']):
        pytest.skip('liteparse + ocria-nano weights not installed in current user environment')

    sample = ocria_parser.generate_sample_invoice_png(tmp_path / 'real_invoice.png')
    res = ocria_parser.parse_document(sample, backend='ocria-nano', dpi=200, keep_headers_footers=True)

    assert res.total_pages == 1
    assert res.elapsed_ms > 0
    assert res.table_count >= 1
    assert res.avg_confidence is not None and res.avg_confidence >= 0.80
    assert 'NAUM-2026-1130' in res.markdown
    assert 'studio@naum.local' in res.extracted_fields['emails']
    assert '2026-11-30' in res.extracted_fields['dates']
    assert res.pages[0].tables[0].rows[0][0].startswith('Service')


def test_http_server_endpoints_and_security(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    srv = ocria_app.create_server(
        '127.0.0.1',
        0,
        repo_root=repo_root,
        exports_dir=tmp_path / 'exports',
        uploads_dir=tmp_path / 'uploads',
        parser_factory=_fake_parser_factory,
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{port}'
    try:
        with urllib.request.urlopen(f'{base}/', timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode('utf-8')
            assert 'OCRia-nano-1' in html

        status, health = _http_json(f'{base}/api/health')
        assert status == 200
        assert health['ok'] is True
        assert 'ocria-nano' in health['allowed_backends']

        status, sample_res = _http_json(f'{base}/api/sample', method='POST', payload={'backend': 'ocria-nano'})
        assert status == 200
        assert sample_res['ok'] is True
        assert sample_res['table_count'] == 1
        md_name = sample_res['artifacts']['markdown_file']

        with urllib.request.urlopen(f'{base}/exports/{md_name}', timeout=5) as resp:
            assert resp.status == 200
            assert 'INVOICE #INV-2026-42' in resp.read().decode('utf-8')

        sample_png = ocria_parser.generate_sample_invoice_png(tmp_path / 'upload.png')
        b64 = base64.b64encode(sample_png.read_bytes()).decode('ascii')
        status, parse_res = _http_json(
            f'{base}/api/parse',
            method='POST',
            payload={'filename': 'client_bill.png', 'content_base64': b64, 'backend': 'ocria-nano'},
        )
        assert status == 200
        assert parse_res['source_name'].startswith('client_bill_')

        status, bad_ext = _http_json(
            f'{base}/api/parse',
            method='POST',
            payload={'filename': 'bad.exe', 'content_base64': b64},
        )
        assert status == 400
        assert bad_ext['ok'] is False

        status, hist = _http_json(f'{base}/api/history')
        assert status == 200
        assert len(hist['items']) >= 2

        for traversal in ('/exports/../docparse.html', '/exports/%2e%2e/docparse.html', '/exports/missing.md'):
            req = urllib.request.Request(f'{base}{traversal}')
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=5)
            assert exc.value.code == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_cli_sample_smoke(tmp_path: Path) -> None:
    rc = ocria_parser.main(['--sample', '--out-dir', str(tmp_path / 'cli_out')])
    assert rc == 0
    assert (tmp_path / 'cli_out' / 'sample_invoice.md').is_file()
    assert (tmp_path / 'cli_out' / 'sample_invoice.json').is_file()
    assert (tmp_path / 'cli_out' / 'sample_invoice_p1_t1.csv').is_file()
