# OCRia-nano-1 Document & Table Parser MVP — Requirements (Spec)

Источник идеи: Opportunity Radar (`llamaindex/OCRia-nano-1`, https://huggingface.co/llamaindex/OCRia-nano-1).
Лицензия модели: **ocria-nano-1-license** (модифицированная OpenRAIL-M).
- Разрешено бесплатное и коммерческое использование на собственных проектах при годовой выручке и привлечённом финансировании организации < $2M.
- Запрещено использовать модель как часть конкурирующего публичного сервиса парсинга документов (Competing Service).
- Рантайм `LiteParse` — Apache-2.0, `ONNX Runtime` — MIT.
Бюджет: **0 грн** дополнительных расходов (локальный CPU-VPS, ONNX 8.1M параметров, без GPU и без платных API).

## Требования

1. **CPU-парсер документов на базе LiteParse + OCRia-nano-1 (`scripts/ocria_parser.py`):**
   - Поддержка форматов: PDF, PNG, JPG/JPEG, WebP, BMP, TIFF, DOCX, XLSX, PPTX, TXT/MD.
   - Интеграция с `liteparse.LiteParse(ocr_backend="ocria-nano", ...)` с поддержкой переключения бэкенда (`ocria-nano` / `tesseract`), настройки `dpi`, `keep_headers_footers` (по умолчанию `True`, чтобы не терять шапки счётов/заголовки), `extract_blocks=True`, `max_pages` и `ocr_language`.
   - Автопроверка доступности `liteparse` и установленной модели `ocria-nano` (`get_runtime_status()`), включая лицензионную памятку.

2. **Структурированное извлечение и аналитика качества:**
   - Извлечение Markdown (`markdown`), чистого текста (`text`), блоков разметки (`blocks`: `heading`, `paragraph`, `merged_table`, `list`, `page_header`, `page_footer` и др. с `bbox`), таблиц в 2D-массив и CSV (`tables`), а также строк текста с `confidence` и координатами (`text_items`).
   - Диагностика OCR: время обработки в мс (`elapsed_ms`), скорость (стр/сек), средняя уверенность (`avg_confidence`), число строк с низкой уверенностью (`< 0.75`), распределение типов блоков.
   - Эвристический экстрактор ключевых полей (`extract_structured_fields`): номера документов (`№ ...`, `#...`), даты, суммы (UAH/USD/EUR/грн), email, URL, IBAN (маскированный вывод при необходимости).

3. **Безопасность и защита файлов:**
   - Строгий allowlist расширений файлов, защита от path traversal (`resolve().is_relative_to(...)`), проверка лимита размера файла (`MAX_FILE_BYTES = 20 MB`), защита от `..` в именах экспортируемых файлов.
   - Экспорт артефактов (`.md`, `.json`, `_table_N.csv`) в локальную директорию `exports/` с безопасными именами.

4. **Локальный Web UI и JSON API (`scripts/ocria_app.py` + `docparse.html`):**
   - Сервер на Python stdlib `ThreadingHTTPServer`, привязанный к `127.0.0.1:8772`.
   - Эндпоинты: `GET /` (`docparse.html`), `GET /api/health`, `POST /api/parse` (multipart или JSON/base64 загрузка файла), `POST /api/sample` (генерация синтетического счёта с таблицей на лету и прогон через парсер), `GET /api/history`, `GET /exports/<file>`.
   - Одностраничный интерфейс: drag-and-drop загрузка, выбор бэкенда (`ocria-nano` / `tesseract`), переключатель `keep_headers_footers` и `DPI`, кнопка «Тестовый счёт (1 клик)», 4 вкладки результата (Markdown, Таблицы + CSV, Блоки и поля, JSON), предупреждение о лицензии.

5. **Автотесты `pytest`:**
   - Покрытие сериализации, CSV-экспорта, эвристики полей, валидации путей и расширений, mock-инференса, реального CPU-прогона `OCRia-nano-1` по сгенерированному изображению с таблицей, и всех HTTP-эндпоинтов.
