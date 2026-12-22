# Local Note Agent

Локальное приложение для заметок и личной базы знаний, находящееся в разработке.
Цель проекта — собирать материалы через веб и Telegram, искать их по смыслу
и получать ответы с помощью сменяемых языковых моделей.

Целевой стек: Python, FastAPI, PostgreSQL с pgvector, Psycopg 3,
React и TypeScript. Архитектура предусматривает отдельные HTTP-адаптеры моделей.

## Быстрый старт

Нужны Docker с Compose v2 (`--wait`), Make и OpenSSL.

```sh
make init
make up
make status
make down
```

Веб доступен на [127.0.0.1:8080](http://127.0.0.1:8080), API на
[127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). При первом запуске
Compose применяет миграции и загружает модели. Telegram включается токеном
`NOTE_AGENT_TELEGRAM_TOKEN` в `.env`. `make down` сохраняет базы, оригиналы
и веса моделей.

## Документация

- [Разработка и запуск](docs/development.md)
- [Результаты оценки поиска и ответов чата](docs/experiments/t22.md)
- [Архитектура и контракты](docs/architecture.md)
- [Состояние реализации и ограничения](docs/work-plan.md)
- [Организация совместной разработки](docs/team_distribution.md)
- [Правила для кодинговых агентов](AGENTS.md)
- [Провайдеры генерации](docs/model-providers.md)
