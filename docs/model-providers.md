# Провайдеры генерации

Генерация использует OpenAI-compatible Chat Completions, native tool calls
и JSON mode (`response_format.type=json_object`). Совместимость каждого
конкретного маршрута проверяется отдельно. Embeddings и ASR имеют свои
endpoint и настройки. Смена генерации сохраняет существующий индекс.

| Профиль | Endpoint генерации | Модель |
|---|---|---|
| Docker CPU / Linux NVIDIA | `http://ollama:11434/v1` | `qwen3:8b` |
| Polza.ai | `https://polza.ai/api/v1` | Явно задаётся через `POLZA_MODEL` |
| Прямой OpenAI (нативно, по настройке) | `https://api.openai.com/v1` | `gpt-4.1-mini` |

Для Polza укажите `POLZA_API_KEY` в окружении или в игнорируемом `.env`.
Укажите согласованный ID из каталога в `POLZA_MODEL`. Профиль требует явного выбора модели и ключа. Перед платным прогоном согласуйте предел расходов. Приложение отправляет `max_tokens`,
`temperature`, схему инструментов для чата и JSON mode для обогащения.
Базовый URL и модель зафиксированы по документации. Доступность маршрута,
параметров, баланс и квоты проверяются с ключом конкретного аккаунта.
При первом запуске используйте новый диалог и отдельную базу с синтетикой.
Для согласованного маршрута задайте `POLZA_OPTIONS` как JSON с параметрами
`provider` по документации Polza.ai. Например, `provider.only` ограничивает
список доступных маршрутов, а `provider.max_price` ограничивает тариф.
Лимит тарифа относится к единице тарификации. Для общего лимита прогона
учитывайте число запросов и объём входных и выходных токенов.

```sh
make init
# Задайте POLZA_MODEL и POLZA_API_KEY перед запуском.
export COMPOSE_PROJECT_NAME=note-agent-polza
export NOTE_AGENT_PORT=18091 NOTE_AGENT_WEB_PORT=18092
export COMPOSE="docker compose -f compose.yaml -f compose.polza.yaml"
make up
make status
make down
```

Профиль пропускает загрузку локальной генеративной модели. Содержимое заметок,
переданное для обогащения и ответа, отправляется провайдеру. Храните секрет
отдельно от корпуса. Не используйте полную распечатку `docker compose config`
для диагностики окружения с ключом.

- [Polza.ai API и ошибки](https://github.com/polza-ai/docs/blob/main/api-reference/introduction.mdx)
- [Polza.ai Chat Completions](https://github.com/polza-ai/docs/blob/main/gaidy/chat-completions.mdx)
- [Публичный каталог Polza.ai](https://polza.ai/models)
- [GPT-4.1 mini в OpenAI](https://developers.openai.com/api/docs/models/gpt-4.1-mini)
- [Настройки маршрутизации и цены Polza.ai](https://polza.ai/alternatives/openrouter)
