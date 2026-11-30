# Privacy Eraser MVP — Design

## Архитектура модулей

1. `data/brokers_registry.json` и `data/NOTICE.md`:
   - Снимок открытого реестра дата-брокеров (CA/OR/TX + privacy-страницы платформ) из `gary23w/f-ck_data_brokers` и фиксация условий MIT / public records.

2. `scripts/privacy_eraser.py` — ядро бизнес-логики (100% Python stdlib):
   - **Хранилище и безопасность**: `PrivacyEraserError`, `load_state()`, `save_state()` (атомарный `os.replace` + `chmod 0o600`), `safe_export_path()` (strict `SAFE_EXPORT_RE` + `is_relative_to`).
   - **Профиль и юрисдикции**: `set_profile()`, `get_jurisdictions()`, `get_regional_tips()` (13 юрисдикций: `PLACES`, `LAW_NAME`, `LAW_TEXT`, `DEADLINE_DAYS`, `REGULATOR`).
   - **Реестр брокеров**: `load_bundled_registry()`, `sync_registry()`, `search_brokers()`, `skip_brokers()`, `add_custom_broker()`, `parse_ca_registry_csv()`.
   - **Движок писем и форм**: `prepare_letters()`, `prepare_forms()`, `build_mailto_link()`, `build_gmail_link()`, `render_eml_bytes()`, `export_eml_draft()`, `mark_sent()`.
   - **Анализатор ответов и эскалация**: `classify_reply()`, `teach_rule()`, `process_reply()`, `handle_form_demands_id()`, `run_chase()`, `get_status()`, `seed_demo_workspace()`.
   - **CLI (`main()`)**: `status`, `demo`, `letters`, `reply`, `chase`.

3. `scripts/privacy_eraser_app.py` + `privacy-eraser.html` — локальный Web UI и JSON API (`127.0.0.1:8773`):
   - `PrivacyEraserHTTPHandler` на базе `http.server.ThreadingHTTPServer`, слушающий `127.0.0.1` по умолчанию.
   - Эндпоинты: `GET /`, `GET /api/health`, `GET /api/jurisdictions`, `GET /api/status`, `POST /api/profile`, `POST /api/demo`, `GET /api/brokers`, `POST /api/brokers/add`, `POST /api/brokers/skip`, `POST /api/letters`, `POST /api/forms`, `POST /api/mark-sent`, `POST /api/reply`, `POST /api/teach`, `POST /api/noid`, `POST /api/chase`, `GET /exports/<file>`.
   - Защита ответов: `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, безопасный рендер HTML в браузере через `textContent` / escaping.

4. `tests/test_privacy_eraser.py` — набор автотестов `pytest`:
   - Минимизация данных, валидация профиля, `0o600` и атомарное сохранение состояния.
   - Все 13 юрисдикций, сроки, региональные подсказки, `keep_account` vs `delete_all`.
   - Загрузка и дедупликация `brokers_registry.json`, поиск/фильтры/skip/add, CSV-парсинг и инъекция mock-fetcher.
   - Классификатор ответов (включая отрицания `NOT_NEEDED`, отложенные формулировки `NOT_YET`, условные `IF_WE_NEED`), `teach_rule` с защитой от PII, доменная защита `moved`.
   - Полный цикл эскалации (`draft -> sent -> wants_id -> answered -> refused -> final_notice -> chase complaint`), сценарий `form -> noid -> id_wall`, просроченные `reminder`.
   - Экспорт `.eml`, порог `MAILTO_LIMIT`, защита от path traversal и все HTTP-эндпоинты API.
