# Privacy Eraser MVP — Tasks

- [x] Развернуть чистый worktree `feat/privacy-eraser-mvp` от `main` в `/opt/antigravity/privacy-eraser-mvp`
- [x] Проверить лицензию `MIT` исходного проекта `gary23w/f-ck_data_brokers` и статус публичных реестров брокеров
- [x] Оформить спеки `.kiro/specs/privacy-eraser-mvp/`
- [x] Подготовить `data/brokers_registry.json` и `data/NOTICE.md`
- [x] Реализовать ядро `scripts/privacy_eraser.py` (13 юрисдикций, реестр, письма/формы/`.eml`, классификатор, эскалация, CLI)
- [x] Реализовать `scripts/privacy_eraser_app.py` и `privacy-eraser.html` (локальный HTTP API + Web UI + 1-клик демо)
- [x] Написать автотесты `tests/test_privacy_eraser.py` и прогнать `pytest -q` (9 passed)
- [x] Проверить `/var/lib/naum-studio/team_memory.md` (только чтение `0664 root:root` для `antigravity-pro` — урок передан в отчёте), запушить ветку и открыть Draft PR
