# OCRia-nano-1 MVP — Design

## Архитектура модулей

1. `scripts/ocria_parser.py` — ядро локального парсинга и извлечения структуры:
   - Константы и безопасность: `ALLOWED_EXTENSIONS`, `MAX_FILE_BYTES`, `validate_document_path()`, `sanitize_stem()`.
   - Статус рантайма: `get_runtime_status()` проверяет наличие пакета `liteparse` и модели `ocria-nano` через `liteparse.models.list()`, возвращает версию, путь и статус лицензии `ocria-nano-1-license`.
   - Движок парсинга: `parse_document(file_path, *, backend="ocria-nano", dpi=200.0, keep_headers_footers=True, max_pages=None, ocr_language=None, parser_factory=None) -> DocumentParseResult`.
     - Внедряемый `parser_factory` позволяет подменять `LiteParse` в изолированных unit-тестах и прогонять реальный ONNX CPU-инференс в интеграционных тестах.
   - Постобработка:
     - `tables_to_csv(tables)` — преобразует извлечённые `merged_table` / `table` блоки в RFC 4180 CSV.
     - `extract_structured_fields(text)` — извлекает номера документов, даты, денежные суммы, email, URL и IBAN с дедупликацией.
     - `save_parse_artifacts(result, output_dir)` — сохраняет `.md`, `.json` и `.csv` таблиц с безопасными именами.
     - `generate_sample_invoice_png(dest_path)` — создаёт на лету PNG-счёт с таблицей через Pillow для 1-клик демо без внешних файлов.
   - CLI (`main()`): `python3 scripts/ocria_parser.py <file> [--backend ocria-nano|tesseract] [--out-dir exports] [--json]`.

2. `scripts/ocria_app.py` + `docparse.html` — локальный Web UI и JSON API (`127.0.0.1:8772`):
   - `ThreadingHTTPServer`, слушающий только `127.0.0.1` по умолчанию.
   - Поддержка `POST /api/parse` (JSON `{filename, content_base64, backend, dpi, keep_headers_footers}` — без сторонних multipart-зависимостей и с контролем размера).
   - Поддержка `POST /api/sample` — генерирует образец счёта с таблицей, прогоняет через `parse_document` и возвращает полный результат + ссылки на экспорт.
   - Защищённая отдача `/exports/<filename>` с `SAFE_EXPORT_RE` и `resolve().is_relative_to(...)`.

3. `tests/test_ocria_parser.py` — набор автотестов `pytest`:
   - Валидация путей/расширений/лимитов размера.
   - Mock-пайплайн: структура блоков, таблица → CSV, расчёт уверенности и времени, fallback.
   - Эвристика ключевых полей (счета, суммы, даты, email, IBAN).
   - Реальный CPU-тест `OCRia-nano-1` на сгенерированном PNG-счёте с таблицей (проверка извлечения таблицы и текста).
   - HTTP API тесты (`GET /`, `/api/health`, `POST /api/sample`, `POST /api/parse`, `/api/history`, `/exports/...` + traversal block).
