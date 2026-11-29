#!/usr/bin/env python3
"""Local CPU document & table parser powered by LlamaIndex LiteParse + OCRia-nano-1 (0 UAH)."""
from __future__ import annotations

import argparse
import csv
import dataclasses
import io
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

ALLOWED_EXTENSIONS: frozenset[str] = frozenset({
    '.pdf', '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff',
    '.docx', '.xlsx', '.pptx', '.txt', '.md',
})
ALLOWED_BACKENDS: frozenset[str] = frozenset({'ocria-nano', 'tesseract'})
MAX_FILE_BYTES = 20 * 1024 * 1024  # 20 MB guard for CPU-VPS
LOW_CONFIDENCE_THRESHOLD = 0.75

LICENSE_NOTICE = {
    'model': 'llamaindex/OCRia-nano-1',
    'license_name': 'ocria-nano-1-license (OpenRAIL-M modified)',
    'commercial_limit': 'Allowed for internal/commercial use below $2M annual revenue & funding; competing OCR/parsing SaaS prohibited.',
    'runtime_license': 'LiteParse (Apache-2.0) + ONNX Runtime (MIT)',
    'cost_uah': 0,
}

_DOC_NUMBER_RE = re.compile(
    r'(?:INVOICE|INV|BILL|ORDER|CONTRACT|РАХУНОК|СЧЁТ|СЧЕТ|ДОГОВОР|ДОГОВІР|№|(?<!^)#)\s*[#№:\-]*\s*(?=[A-Z0-9\-/]*\d)([A-Z0-9][A-Z0-9\-/]{2,24})',
    re.IGNORECASE | re.MULTILINE,
)
_DATE_RE = re.compile(
    r'\b(?:\d{4}-\d{2}-\d{2}|\d{2}[./]\d{2}[./]\d{4})\b',
)
_AMOUNT_RE = re.compile(
    r'(?<!\w)(?:(?:UAH|USD|EUR|PLN|GBP)\s*\d[\d\s,.]{0,16}|\d[\d\s]{0,12}[.,]\d{2}\s*(?:UAH|USD|EUR|PLN|грн|₴|\$|€)|(?:\$|€|₴)\s*\d[\d\s,.]{0,16})',
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r'\b[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}\b')
_URL_RE = re.compile(r'\bhttps?://[^\s<>"\')]+', re.IGNORECASE)
_IBAN_RE = re.compile(r'\b[A-Z]{2}\d{2}[A-Z0-9]{11,26}\b')
_SAFE_STEM_RE = re.compile(r'[^a-zA-Z0-9._-]+')


@dataclass
class BBox:
    x: float
    y: float
    width: float
    height: float


@dataclass
class TextLineInfo:
    text: str
    confidence: float | None
    bbox: BBox | None = None
    word_count: int = 0


@dataclass
class TableData:
    page_num: int
    table_index: int
    rows: list[list[str]]
    csv_text: str
    bbox: BBox | None = None


@dataclass
class LayoutBlockInfo:
    kind: str
    text: str
    level: int | None = None
    bbox: BBox | None = None


@dataclass
class PageResult:
    page_num: int
    width: float
    height: float
    text: str
    markdown: str
    blocks: list[LayoutBlockInfo] = field(default_factory=list)
    tables: list[TableData] = field(default_factory=list)
    text_items: list[TextLineInfo] = field(default_factory=list)


@dataclass
class DocumentParseResult:
    source_name: str
    backend: str
    elapsed_ms: int
    total_pages: int
    pages_per_sec: float
    markdown: str
    text: str
    avg_confidence: float | None
    low_confidence_lines: int
    block_counts: dict[str, int]
    table_count: int
    extracted_fields: dict[str, list[str]]
    pages: list[PageResult] = field(default_factory=list)
    license_notice: dict[str, Any] = field(default_factory=lambda: dict(LICENSE_NOTICE))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sanitize_stem(name: str) -> str:
    """Produce a safe filesystem stem without path separators or hidden traversal."""
    stem = Path(name).stem.strip()
    cleaned = _SAFE_STEM_RE.sub('_', stem).strip('._-')
    return (cleaned or 'document')[:64]


def validate_document_path(
    file_path: str | Path,
    *,
    allowed_root: Path | None = None,
    max_bytes: int = MAX_FILE_BYTES,
) -> Path:
    """Validate that a document exists, fits within limits, and has an allowed extension."""
    target = Path(file_path).resolve()
    if allowed_root is not None:
        root = allowed_root.resolve()
        if not target.is_relative_to(root):
            raise ValueError(f'Path escapes allowed root: {target}')
    if not target.is_file():
        raise FileNotFoundError(f'Document not found: {target}')
    ext = target.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f'Unsupported file extension {ext!r}; allowed: {sorted(ALLOWED_EXTENSIONS)}')
    size = target.stat().st_size
    if size <= 0:
        raise ValueError('Document file is empty')
    if size > max_bytes:
        raise ValueError(f'Document exceeds size limit ({size} > {max_bytes} bytes)')
    return target


def get_runtime_status() -> dict[str, Any]:
    """Inspect whether liteparse Python package and ocria-nano ONNX weights are installed."""
    status: dict[str, Any] = {
        'liteparse_installed': False,
        'liteparse_version': None,
        'ocria_nano_installed': False,
        'ocria_nano_version': None,
        'ocria_nano_path': None,
        'ocria_nano_size_mb': None,
        'license': dict(LICENSE_NOTICE),
    }
    try:
        import liteparse
        from liteparse import models as lp_models

        status['liteparse_installed'] = True
        status['liteparse_version'] = getattr(liteparse, '__version__', None)
        installed = lp_models.list()
        for item in installed:
            if getattr(item, 'name', None) == 'ocria-nano':
                status['ocria_nano_installed'] = bool(getattr(item, 'complete', True))
                status['ocria_nano_version'] = getattr(item, 'version', None)
                status['ocria_nano_path'] = str(getattr(item, 'path', ''))
                size_bytes = getattr(item, 'size_bytes', 0) or 0
                status['ocria_nano_size_mb'] = round(size_bytes / (1024 * 1024), 1)
                break
    except Exception as exc:  # pragma: no cover - defensive runtime check
        status['error'] = str(exc)
    return status


def _to_bbox(raw_bbox: Any) -> BBox | None:
    if raw_bbox is None:
        return None
    if isinstance(raw_bbox, BBox):
        return raw_bbox
    if isinstance(raw_bbox, dict):
        return BBox(
            x=round(float(raw_bbox.get('x', 0.0)), 2),
            y=round(float(raw_bbox.get('y', 0.0)), 2),
            width=round(float(raw_bbox.get('width', 0.0)), 2),
            height=round(float(raw_bbox.get('height', 0.0)), 2),
        )
    if all(hasattr(raw_bbox, attr) for attr in ('x', 'y', 'width', 'height')):
        return BBox(
            x=round(float(raw_bbox.x), 2),
            y=round(float(raw_bbox.y), 2),
            width=round(float(raw_bbox.width), 2),
            height=round(float(raw_bbox.height), 2),
        )
    return None


def rows_to_csv(rows: list[list[str]]) -> str:
    """Serialize a 2D table of strings into RFC 4180 CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\n')
    for row in rows:
        writer.writerow([str(cell).strip() for cell in row])
    return buf.getvalue()


def extract_structured_fields(text: str) -> dict[str, list[str]]:
    """Extract common business document entities from parsed text deterministically."""
    def _unique(matches: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for item in matches:
            clean = re.sub(r'\s+', ' ', item).strip()
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)
        return out

    ibans = []
    for raw_iban in _IBAN_RE.findall(text):
        masked = f'{raw_iban[:4]}...{raw_iban[-4:]}' if len(raw_iban) > 10 else raw_iban
        ibans.append(masked)

    return {
        'doc_numbers': _unique(_DOC_NUMBER_RE.findall(text)),
        'dates': _unique(_DATE_RE.findall(text)),
        'amounts': _unique(_AMOUNT_RE.findall(text)),
        'emails': _unique(_EMAIL_RE.findall(text)),
        'urls': _unique(_URL_RE.findall(text)),
        'ibans_masked': _unique(ibans),
    }


def _default_parser_factory(
    *,
    backend: str,
    dpi: float,
    keep_headers_footers: bool,
    max_pages: int | None,
    ocr_language: str | None,
) -> Any:
    from liteparse import LiteParse

    kwargs: dict[str, Any] = {
        'ocr_enabled': True,
        'ocr_backend': backend,
        'dpi': dpi,
        'output_format': 'markdown',
        'extract_blocks': True,
        'keep_headers_footers': keep_headers_footers,
        'quiet': True,
    }
    if max_pages is not None:
        kwargs['max_pages'] = int(max_pages)
    if ocr_language:
        kwargs['ocr_language'] = ocr_language
    return LiteParse(**kwargs)


def _normalize_table_rows(raw_rows: Any) -> list[list[str]]:
    normalized: list[list[str]] = []
    if not raw_rows:
        return normalized
    for row in raw_rows:
        cells: list[str] = []
        for cell in row:
            if isinstance(cell, str):
                cells.append(cell.strip())
            elif isinstance(cell, dict):
                cells.append(str(cell.get('text', '')).strip())
            else:
                cells.append(str(getattr(cell, 'text', '') or '').strip())
        if any(cells):
            normalized.append(cells)
    return normalized


def parse_document(
    file_path: str | Path,
    *,
    backend: str = 'ocria-nano',
    dpi: float = 200.0,
    keep_headers_footers: bool = True,
    max_pages: int | None = None,
    ocr_language: str | None = None,
    allowed_root: Path | None = None,
    parser_factory: Callable[..., Any] | None = None,
) -> DocumentParseResult:
    """Parse a document on CPU using LiteParse + OCRia-nano-1 (or tesseract) into structured output."""
    if backend not in ALLOWED_BACKENDS:
        raise ValueError(f'Unsupported backend {backend!r}; expected one of {sorted(ALLOWED_BACKENDS)}')
    if dpi < 72 or dpi > 600:
        raise ValueError('dpi must be between 72 and 600')

    target = validate_document_path(file_path, allowed_root=allowed_root)
    factory = parser_factory or _default_parser_factory

    t0 = time.perf_counter()
    parser = factory(
        backend=backend,
        dpi=float(dpi),
        keep_headers_footers=bool(keep_headers_footers),
        max_pages=max_pages,
        ocr_language=ocr_language,
    )
    raw = parser.parse(str(target))
    elapsed_ms = max(1, int(round((time.perf_counter() - t0) * 1000)))

    pages_out: list[PageResult] = []
    block_counts: dict[str, int] = {}
    confidences: list[float] = []
    low_conf = 0
    table_total = 0

    for idx, raw_page in enumerate(getattr(raw, 'pages', []) or [], start=1):
        page_num = int(getattr(raw_page, 'page_num', idx) or idx)
        blocks_out: list[LayoutBlockInfo] = []
        tables_out: list[TableData] = []
        table_idx = 0

        for blk in getattr(raw_page, 'blocks', []) or []:
            kind = str(getattr(blk, 'kind', 'unknown') or 'unknown')
            block_counts[kind] = block_counts.get(kind, 0) + 1
            bbox = _to_bbox(getattr(blk, 'bbox', None))
            raw_rows = getattr(blk, 'rows', None)
            if raw_rows:
                rows = _normalize_table_rows(raw_rows)
                if rows:
                    table_idx += 1
                    table_total += 1
                    tables_out.append(
                        TableData(
                            page_num=page_num,
                            table_index=table_idx,
                            rows=rows,
                            csv_text=rows_to_csv(rows),
                            bbox=bbox,
                        )
                    )
            blk_text = str(getattr(blk, 'text', None) or '').strip()
            blocks_out.append(
                LayoutBlockInfo(
                    kind=kind,
                    text=blk_text,
                    level=getattr(blk, 'level', None),
                    bbox=bbox,
                )
            )

        items_out: list[TextLineInfo] = []
        for item in getattr(raw_page, 'text_items', []) or []:
            conf_raw = getattr(item, 'confidence', None)
            conf = round(float(conf_raw), 4) if conf_raw is not None else None
            if conf is not None:
                confidences.append(conf)
                if conf < LOW_CONFIDENCE_THRESHOLD:
                    low_conf += 1
            words = getattr(item, 'words', None) or []
            items_out.append(
                TextLineInfo(
                    text=str(getattr(item, 'text', '') or ''),
                    confidence=conf,
                    bbox=_to_bbox(item),
                    word_count=len(words),
                )
            )

        page_text = str(getattr(raw_page, 'text', '') or '').strip()
        page_md = str(getattr(raw_page, 'markdown', None) or page_text).strip()
        pages_out.append(
            PageResult(
                page_num=page_num,
                width=round(float(getattr(raw_page, 'width', 0.0) or 0.0), 2),
                height=round(float(getattr(raw_page, 'height', 0.0) or 0.0), 2),
                text=page_text,
                markdown=page_md,
                blocks=blocks_out,
                tables=tables_out,
                text_items=items_out,
            )
        )

    markdown = str(getattr(raw, 'text', '') or '').strip()
    if not markdown and pages_out:
        markdown = '\n\n'.join(p.markdown for p in pages_out if p.markdown)
    plain_text = '\n\n'.join(p.text for p in pages_out if p.text).strip() or markdown

    total_pages = int(getattr(raw, 'num_pages', 0) or getattr(raw, 'total_pages', 0) or len(pages_out) or 1)
    pages_per_sec = round(total_pages / max(elapsed_ms / 1000.0, 0.001), 2)
    avg_conf = round(sum(confidences) / len(confidences), 4) if confidences else None

    return DocumentParseResult(
        source_name=target.name,
        backend=backend,
        elapsed_ms=elapsed_ms,
        total_pages=total_pages,
        pages_per_sec=pages_per_sec,
        markdown=markdown,
        text=plain_text,
        avg_confidence=avg_conf,
        low_confidence_lines=low_conf,
        block_counts=block_counts,
        table_count=table_total,
        extracted_fields=extract_structured_fields(f'{markdown}\n{plain_text}'),
        pages=pages_out,
    )


def save_parse_artifacts(result: DocumentParseResult, output_dir: str | Path, *, run_id: str | None = None) -> dict[str, Any]:
    """Save markdown, structured JSON, and per-table CSV exports into output_dir."""
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = sanitize_stem(result.source_name)
    prefix = f'{stem}_{sanitize_stem(run_id)}' if run_id else stem

    md_path = out_dir / f'{prefix}.md'
    json_path = out_dir / f'{prefix}.json'

    md_path.write_text(result.markdown + '\n', encoding='utf-8')
    csv_files: list[str] = []
    for page in result.pages:
        for tbl in page.tables:
            csv_name = f'{prefix}_p{page.page_num}_t{tbl.table_index}.csv'
            (out_dir / csv_name).write_text(tbl.csv_text, encoding='utf-8')
            csv_files.append(csv_name)

    payload = result.to_dict()
    payload['artifacts'] = {
        'markdown_file': md_path.name,
        'json_file': json_path.name,
        'csv_files': csv_files,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return payload['artifacts']


def generate_sample_invoice_png(dest_path: str | Path) -> Path:
    """Create a realistic synthetic invoice image with a clean table for zero-asset CPU demos."""
    from PIL import Image, ImageDraw, ImageFont

    out = Path(dest_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    font_title = None
    font_body = None
    for candidate in (
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
    ):
        if Path(candidate).exists():
            font_title = ImageFont.truetype(candidate, 24)
            break
    for candidate in (
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf',
    ):
        if Path(candidate).exists():
            font_body = ImageFont.truetype(candidate, 18)
            break

    img = Image.new('RGB', (960, 620), 'white')
    draw = ImageDraw.Draw(img)

    draw.text((48, 32), 'INVOICE #NAUM-2026-1130', fill='black', font=font_title)
    draw.text((48, 72), 'Date: 2026-11-30  |  Contact: studio@naum.local', fill='black', font=font_body)
    draw.text((48, 102), 'Client: Kyiv AI Pro Lab (CPU-VPS Demo)', fill='black', font=font_body)

    # Table box and grid lines
    left, top, right, bottom = 48, 155, 900, 395
    draw.rectangle([left, top, right, bottom], outline='black', width=2)
    for y in (210, 270, 330):
        draw.line([left, y, right, y], fill='black', width=2 if y == 210 else 1)
    for x in (480, 670):
        draw.line([x, top, x, bottom], fill='black', width=2)

    rows = [
        ('Service / Module', 'Runtime', 'Cost (UAH)'),
        ('OCRia-nano-1 Line Detection', 'ONNX CPU', '0.00'),
        ('LayoutNet Table Extraction', 'ONNX CPU', '0.00'),
        ('Total Payable', '0 UAH Tier', '0.00 UAH'),
    ]
    y_positions = (172, 228, 288, 348)
    for row, y_pos in zip(rows, y_positions):
        draw.text((64, y_pos), row[0], fill='black', font=font_body)
        draw.text((498, y_pos), row[1], fill='black', font=font_body)
        draw.text((688, y_pos), row[2], fill='black', font=font_body)

    draw.text((48, 440), 'Notes: Extracted locally on CPU without cloud OCR APIs.', fill='black', font=font_body)
    img.save(out, format='PNG')
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='OCRia-nano-1 Local CPU Document & Table Parser')
    parser.add_argument('file', nargs='?', help='Path to PDF, image, DOCX, or XLSX file')
    parser.add_argument('--sample', action='store_true', help='Generate and parse a sample invoice PNG')
    parser.add_argument('--backend', choices=sorted(ALLOWED_BACKENDS), default='ocria-nano')
    parser.add_argument('--dpi', type=float, default=200.0)
    parser.add_argument('--no-headers-footers', action='store_true', help='Strip page headers and footers')
    parser.add_argument('--max-pages', type=int, default=None)
    parser.add_argument('--out-dir', default='exports', help='Directory for .md/.json/.csv artifacts')
    parser.add_argument('--json', action='store_true', help='Print full JSON result instead of Markdown')
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    if args.sample:
        sample_path = out_dir / 'sample_invoice.png'
        target = generate_sample_invoice_png(sample_path)
    elif args.file:
        target = Path(args.file)
    else:
        parser.error('Provide a document path or --sample')
        return 2

    res = parse_document(
        target,
        backend=args.backend,
        dpi=args.dpi,
        keep_headers_footers=not args.no_headers_footers,
        max_pages=args.max_pages,
    )
    artifacts = save_parse_artifacts(res, out_dir)
    if args.json:
        payload = res.to_dict()
        payload['artifacts'] = artifacts
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(res.markdown)
        print(f'\n---\n[{res.backend}] {res.total_pages}p in {res.elapsed_ms} ms | tables={res.table_count} | artifacts={artifacts}')
    return 0


if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(main())
