# Руководство пользователя Ari

## Что Такое Ari

Ari - это Linux-first каркас агента с:

- краткосрочной памятью сессии
- долгой curated-памятью
- индексируемым knowledge-слоем
- procedural lessons с `DO` и `AVOID`
- Telegram-ботом
- policy-слоем маршрутизации провайдеров для локальных, бесплатных и платных моделей
- опциональным live LightRAG backend для большой памяти

Он нужен для того, чтобы накапливать полезные знания между задачами, но не превращать память в шумный лог.

## Что Умеет Ari

- открывать и закрывать краткосрочные рабочие сессии
- сохранять устойчивые факты в долгую память
- сохранять большие заметки и reference-материал в knowledge memory
- сохранять парные уроки с успешными и неуспешными паттернами
- искать данные по всем слоям памяти
- показывать рекомендованные перемещения между слоями
- архивировать long-term записи в knowledge
- работать через Telegram
- регистрировать провайдеров моделей и выбирать провайдера для простой или сложной задачи
- учиться более безопасным паузам по смыслу ошибки провайдера, а не только по HTTP-статусу

## Основные Преимущества

- Локальное хранение. Runtime-состояние живет в `.ari/`.
- Три слоя памяти вместо одного смешанного журнала.
- Явная lesson-память для "как делать" и "чего не делать".
- Поисковое извлечение по фактам и knowledge-блокам.
- Telegram workflow с реакциями и одним редактируемым статус-сообщением.
- Основа для policy по провайдерам `local/free/paid`.
- Live LightRAG можно включить без отказа от локального fallback.

## Модель Памяти

### Краткосрочная Память

Краткосрочная память хранит активные заметки сессии, пока задача ещё выполняется.

Используется для:

- временных наблюдений
- промежуточных результатов
- рабочего контекста

Важное правило:

- если short-term заметка слишком длинная, Ari автоматически строит для неё компактную internal capsule
- в активный prompt и в поиск по short-term в первую очередь идёт capsule, а не весь длинный текст

### Fact Memory

Fact memory хранит короткие актуальные факты состояния в формате `key -> value`.

Используется для:

- текущих предпочтений пользователя
- актуальных параметров проекта
- значений, которые могут со временем измениться

Важное правило:

- если новый факт заменяет старый по тому же ключу, Ari не хранит оба как равноправные актуальные значения
- старый факт помечается как superseded, а в prompt идёт только текущий
- простые декларативные сообщения пользователя вроде `my id is 208118` или `мой id: 208118` могут автоматически попадать в fact memory
- вопросы про текущее состояние тянут актуальный факт, а вопросы про прошлое всё ещё могут найти superseded-значение

### Долгая Память

Долгая память хранит компактные переиспользуемые элементы.

Используется для:

- стабильных фактов
- distilled outcomes
- коротких procedural `DO` и `AVOID`

### Knowledge Memory

Knowledge memory хранит более крупные индексируемые блоки.

Используется для:

- длинных заметок
- архивного reference-материала
- полных lesson-блоков
- импортированных документов

По умолчанию knowledge memory локальная. При желании можно включить live LightRAG backend:

- `ARI_AGENT_KNOWLEDGE_BACKEND=lightrag`
- `ARI_AGENT_LIGHTRAG_API_BASE=http://127.0.0.1:9621`
- `ARI_AGENT_LIGHTRAG_TIMEOUT_SEC=30`

Что происходит в этом режиме:

- Ari всё равно сохраняет knowledge локально в SQLite
- `ingest` и `remember-this` дополнительно синхронизируются в LightRAG
- поиск сначала пытается идти через live LightRAG, а при ошибке тихо откатывается на локальный knowledge-индекс
- локальный knowledge-поиск умеет расширять выдачу связанными блоками по документу, теме, источнику и соседним чанкам

## Процедурные Уроки

Ari поддерживает парную lesson-память для повторяющихся задач.

Каждый урок содержит:

- `TOPIC`
- `SUMMARY`
- `DO`
- `AVOID`

Это правильный формат, если агент пришёл к решению только после нескольких ошибочных попыток.

Пример:

- `DO`: зарегистрировать провайдера в loader, добавить интеграционный тест
- `AVOID`: не ограничиваться правкой конфига, не пропускать runtime-регистрацию

## Где Хранятся Данные

По умолчанию Ari хранит данные в:

- `.ari/agent.db`
- `.ari/runtime.json`

`agent.db` содержит сессии, краткосрочные заметки, long-term memories, knowledge chunks и upgrade-записи.

`runtime.json` содержит настройки Telegram и реестр провайдеров.

Важно: у Ari провайдеры хранятся в одном реестре. Сверху есть только routing override-слой для `primary` и `simple`, но нет второй копии описания модели в другом месте конфига.

## Быстрый Старт Через CLI

Инициализация локального хранилища:

```bash
ari init
```

Открытие краткосрочной сессии:

```bash
ari session-open "Add a new token provider"
```

Добавление заметок в активную сессию:

```bash
ari session-note <session-id> "Need to inspect the provider loader first"
```

Закрытие сессии и перенос полезного результата:

```bash
ari session-close <session-id> "Provider integration resolved"
```

Сохранение факта напрямую:

```bash
ari remember "The staging server uses the blue database" --kind semantic
```

Сохранение текущего факта прямо в fact memory:

```bash
ari remember-fact "user id" "208118"
```

Сохранение knowledge-заметки:

```bash
ari remember-this "Large reference note or pasted documentation" --title "Integration Notes"
```

Сохранение парного урока:

```bash
ari remember-lesson "Add token provider" \
  --do "Register the provider in the loader" \
  --do "Add an integration test" \
  --avoid "Do not patch config only" \
  --avoid "Do not skip runtime registration" \
  --summary "Reusable pattern for onboarding providers"
```

Поиск по памяти:

```bash
ari recall "token provider avoid steps" --limit 8
```

## Команды CLI

### Команды Сессий

- `ari init`
  Инициализирует локальное хранилище.
- `ari session-open TASK`
  Открывает новую краткосрочную сессию.
- `ari session-note SESSION_ID TEXT`
  Добавляет заметку в краткосрочную память.
- `ari session-close SESSION_ID SUMMARY [--fact TEXT ...]`
  Закрывает сессию, очищает short-term и переносит distilled facts в long-term.
- `ari session-flush SESSION_ID [--summary TEXT]`
  Вручную переносит текущую short-term session в long-term memory и очищает её short-term notes.

### Команды Памяти

- `ari remember TEXT [--kind episodic|semantic]`
  Сохраняет long-term memory.
- `ari remember-fact KEY VALUE [--source TEXT]`
  Сохраняет текущий факт прямо в fact memory.
- `ari remember-this TEXT [--title TEXT] [--source TEXT]`
  Сохраняет текст прямо в knowledge memory.
- `ari remember-lesson TOPIC [--do TEXT ...] [--avoid TEXT ...] [--summary TEXT]`
  Сохраняет paired procedural lesson с `DO` и `AVOID`.
- `ari recall QUERY [--limit N] [--session-id ID]`
  Ищет по слоям памяти.
- `ari memory-review [--session-id ID]`
  Показывает рекомендуемые перемещения между слоями.
- `ari memory-apply [--session-id ID] [--archive-limit N]`
  Выполняет безопасные автоматические переносы: может сбросить mature short-term session в long-term и архивировать eligible long-term записи в knowledge memory.
- `ari archive-memory MEMORY_ID [--title TEXT]`
  Архивирует long-term запись в knowledge memory.
- `ari ingest TITLE PATH [--source TEXT]`
  Импортирует текстовый или markdown-файл в knowledge memory.
- В Telegram можно просто отправить текстовый, markdown-, code-, PDF-, DOCX-файл или картинку, и Ari загрузит это прямо в knowledge memory.

### Команды Провайдеров

- `ari provider-doctor`
  Показывает покрытие провайдеров, недостающие API key env vars и рекомендуемые bootstrap-команды.
- `ari provider-bootstrap PRESET [--name NAME] [--model MODEL] [--api-base URL] [--api-key-env ENV]`
  Добавляет провайдера из готового пресета. Поддерживаемые пресеты: `ollama-local`, `gemini-free`, `openrouter-free`, `openai-premium`.
- `ari provider-simple PROVIDER MODEL`
  Назначает отдельную provider/model пару только для простых задач, чтобы дешёвая работа не тратила premium reasoning budget.
- `ari provider-simple-clear`
  Очищает override для простых задач и возвращает обычный routed selection.
- `ari provider-primary PROVIDER MODEL`
  Закрепляет основную provider/model пару за главным reasoning lane.
- `ari provider-primary-clear`
  Очищает override основной модели и возвращает обычный routed selection.
- `ari provider-add NAME MODEL [options]`
  Регистрирует провайдера и профиль модели.
- `ari provider-list`
  Показывает сохранённых провайдеров и активные task-type overrides.
- `ari provider-enable PROVIDER`
  Снова включает сохранённого провайдера в routing.
- `ari provider-disable PROVIDER`
  Временно выключает сохранённого провайдера из routing.
- `ari provider-model-remove PROVIDER MODEL`
  Удаляет одну модель из провайдера, не удаляя весь провайдер.
- `ari provider-remove PROVIDER`
  Полностью удаляет провайдера и все его модели.
- `ari provider-pick TASK`
  Выбирает лучшего кандидата провайдер/модель под задачу.
- `ari provider-error PROVIDER MODEL [--message TEXT] [--status-code N] [--error-code CODE] [--retry-after-sec N]`
  Фиксирует rate-limit событие и учит более безопасной паузе.
- `ari provider-request PROVIDER MODEL`
  Отмечает, что запрос к модели начался.
- `ari provider-success PROVIDER MODEL`
  Отмечает, что запрос к модели завершился успешно.

Поддерживаемые опции провайдера:

- `--kind`
- `--api-base`
- `--api-key-env`
- `--local`
- `--paid`
- `--reasoning`
- `--quality`
- `--speed`
- `--cost-tier`
- `--rpm-limit`
- `--tpm-limit`
- `--min-interval-sec`
- `--priority`

Рекомендуемая alpha-последовательность:

```bash
ari provider-doctor
ari provider-bootstrap ollama-local
ari provider-bootstrap gemini-free
ari provider-bootstrap openrouter-free
ari provider-bootstrap openai-premium
ari provider-simple ollama gemma3:4b
export ARI_AGENT_PLANNER_BACKEND=llm
ari provider-doctor
```

Логика уровней мышления:

- `low`: короткие операторские задачи вроде status-check, запоминания факта или запуска известной команды
- `medium`: обычная рабочая реализация, правки кода, подключение провайдера или обновление тестов
- `high`: архитектура, root-cause анализ, сравнение вариантов, research или рискованные production-решения

Для живого LLM-планировщика задай:

- `ARI_AGENT_PLANNER_BACKEND=llm`

Режимы:

- `heuristic` - полностью офлайн-планирование без вызова модели
- `llm` - планирование через выбранного провайдера с автоматическим откатом на heuristic при ошибке
- `auto` - тот же путь, но удобно явно помечает смешанный runtime

### Команда Запуска Агента

- `ari run TASK [--execute] [--session-id ID] [--resolve]`
  Создаёт план и опционально исполняет безопасные команды.

### Команда Апгрейдов

- `ari upgrades`
  Показывает pending self-upgrade proposals.

### Команды Telegram

- `ari setup [--skip-verify]`
  Повторно открывает post-install setup и позволяет оставить, переподключить или пропустить Telegram, а также поправить provider presets без переустановки Ari.
- В Ubuntu-установке installer автоматически создаёт `~/.local/bin/ari`. Если команда `ari` ещё не видна в текущей shell-сессии, можно запускать её прямо по этому пути.
- `ari telegram-connect BOT_TOKEN [--admin-chat-id ID] [--auto-execute]`
  Сохраняет настройки Telegram-бота и проверяет токен.
- `ari telegram-connect BOT_TOKEN [--admin-chat-id ID] [--auto-execute] [--background-worker]`
  Флаг `--background-worker` включает режим очереди, где Telegram принимает задачу, а worker исполняет её в фоне.
- `ari telegram-poll`
  Запускает long polling Telegram.
- В чате Ari также понимает `/status`, `/why`, `/pause`, `/resume`, `/stop`, `/doctor`, `/first_run`, `/provider_doctor`, `/provider_bootstrap <preset>`, `/provider_simple <provider> <model>`, `/provider_simple_clear`, `/trace`, `/jobs`.
- В режиме background-worker Ari переиспользует одно status-сообщение для той же задачи, чтобы показывать прогресс без лишнего спама.
- Для памяти в чате Ari также понимает `запомни это: ...`, `запомни урок: ...`, `/memory_review`, `/memory_apply`, `очисти короткую память: ...`, `/memory_flush ...`.
- Для больших reference-материалов можно просто отправить в Telegram текстовый, markdown-, code-, PDF-, DOCX-файл, скриншот или картинку, и Ari загрузит это в knowledge memory.
- OCR для картинок и скриншотов использует локальный `tesseract`, если он установлен.

## Использование Через Telegram

После настройки Telegram Ari понимает прямые директивы в чате.

### Контракт Автономности

Ari по умолчанию должен продолжать работу сам.

- Он не должен останавливаться только ради вопроса «что делать дальше?», если следующий безопасный шаг очевиден.
- `/status` и `/why` являются командами наблюдения и не должны ставить задачу на паузу.
- `/status` должен показывать не только этап, но и жив ли процесс сейчас, ждёт ли retry cooldown или уже выглядит stale.
- Для быстрых проверок без slash-команд пользователь также может писать по-человечески: `что ты сейчас делаешь`, `покажи очередь`, `покажи последние шаги`.
- `/pause` и `/stop` являются явными командами прерывания.
- Ari должен возвращаться к пользователю только на реальном блокере, нехватке данных или на рискованной развилке с неочевидными последствиями.

### Быстрые Инспекционные Команды

```text
/status
/why
/trace
/jobs
/doctor
/first_run
/provider_doctor
/provider_bootstrap gemini-free
/provider_bootstrap ollama-local
/provider_simple ollama gemma3:4b
/provider_simple_clear
```

- `/status` показывает текущую задачу, фазу, step и liveness.
- `/why` объясняет блокировку и что нужно от пользователя.
- `/trace` показывает последние execution events текущей задачи.
- `/jobs` показывает последние задачи этого чата.
- `/doctor` показывает краткое здоровье рантайма.
- `/first_run` показывает live alpha-чеклист Ubuntu прямо из Telegram.
- `/provider_doctor` показывает покрытие провайдеров, отсутствующие API key env vars и рекомендации по стеку.
- `/provider_bootstrap <preset>` сохраняет безопасный preset провайдера без терминала.
- `/provider_simple <provider> <model>` закрепляет дешёвую модель только за простыми задачами.
- `/provider_simple_clear` убирает этот override для простых задач.

Те же действия можно вызывать и человеческими фразами без slash-команд, например:

- `что происходит?`
- `что сейчас происходит`
- `что сейчас делаешь`
- `что сейчас делаем`
- `почему молчишь`
- `в чём проблема`
- `в чём затык`
- `что за проблема`
- `что дальше`
- `дальше`
- `давай`
- `пауза`
- `подожди`
- `стой`
- `стоп`
- `не надо`
- `проверь память`
- `примени память`
- `сбрось модель простых задач`
- `смени модель на gemma3:4b` - это меняет основную модель агента
- `для простых задач используй ollama gemma3:4b`
- `давай добавим нового провайдера`
- `покажи провайдеров`
- `выключи провайдера openrouter`
- `включи провайдера openrouter`
- `удали провайдера openrouter`
- `удали модель gpt-5 из провайдера openai`

Если написать `покажи провайдеров`, Ari теперь присылает не только текстовый список, но и inline mini-menu Telegram с кнопками для `primary`, `simple`, `on/off` и удаления.

Практически у Ari сейчас четыре полосы выполнения:

- `direct` - часть частых запросов обрабатывается без LLM вообще.
- `low` - короткие операторские задачи.
- `medium` - обычная рабочая реализация.
- `high` - архитектура, исследование, root cause и рискованные решения.

Важно: `low` - это не отдельная встроенная модель. Это тип задачи. Эту полосу можно направить на дешёвую локальную или free модель.

Если нужно работать не с последней задачей, а с конкретной, можно передавать её id или короткий префикс:

```text
/status job-2
/trace job-2
/pause job-2
/resume job-2
/stop job-2
```

### Сохранение Knowledge-Заметки

```text
remember this: the API key is stored in Vault
```

Русский вариант:

```text
запомни это: ключ API хранится в Vault
```

### Сохранение Процедурного Урока

Нужно использовать многострочный блок:

```text
remember lesson:
Add token provider
do:
- register provider in loader
- add integration test
avoid:
- config-only patch
- skipping runtime registration
summary: reusable provider flow
```

Русский вариант:

```text
запомни урок:
Добавление провайдера токенов
правильно:
- зарегистрировать провайдера в loader
- добавить интеграционный тест
не делать:
- не ограничиваться правкой конфига
- не пропускать runtime-регистрацию
итог: повторяемый сценарий подключения
```

### Просмотр Рекомендаций По Памяти

```text
/memory_review
```

### Применение Безопасных Автопереносов

```text
/memory_apply
```

Если у текущей Telegram-задачи есть сессия с уже созревшими заметками, Ari сначала безопасно сбрасывает её short-term в long-term, а затем при необходимости архивирует подходящие long-term записи в knowledge memory.

### Ручной Сброс Короткой Памяти В Long-Term

```text
очисти короткую память: итог задачи подтверждён
```

или

```text
/memory_flush итог задачи подтверждён
```

Эта команда берёт последнюю Telegram-сессию, переносит её выжимку в long-term memory и очищает short-term notes этой сессии.

### Диагностика Runtime Из Telegram

```text
/doctor
```

Команда возвращает краткое состояние рантайма Ari: сводку `ok`/`ok with warnings`/`attention needed`, счётчики job'ов, число провайдеров и главные предупреждения.

## Маршрутизация Провайдеров И Лимиты

В Ari есть provider control plane.

Провайдеры могут быть:

- локальными
- бесплатными
- платными

Модели можно описывать по ожидаемой глубине:

- cheap
- balanced
- premium

Это позволяет строить policy вроде:

- локальные cheap-модели для простых задач
- balanced-модели для обычной работы
- premium paid-модели для сложных и важных задач

### Память Об Ошибках Провайдера

Если провайдер сообщил о проблеме с темпом запросов, Ari может классифицировать смысл ошибки и обучиться большей паузе перед следующими запросами к этой модели.

Это полезно для:

- free-tier моделей
- API с низким RPM
- провайдеров, плохо переносящих burst-нагрузку

При этом разные ошибки не смешиваются:

- лимиты по запросам и токенам могут обучать более безопасной паузе
- временная перегрузка провайдера может давать cooldown без постоянного роста learned interval
- ошибки квоты, авторизации и размера контекста хранятся отдельно, чтобы роутер не делал ложных выводов

### Текущее Состояние

Реестр провайдеров, логика выбора, адаптивная память об ошибках провайдера и live planner-side паузы по routing policy уже реализованы и доступны через CLI и runtime.

В текущей alpha Ari уже применяет маршрутизацию провайдеров и выученные паузы к live LLM-вызовам планировщика. Если позже появятся новые прямые LLM-фичи, они тоже должны идти через этот же routing path, а не обходить его.

## Рекомендуемый Сценарий Работы

- используйте `remember` для стабильных фактов
- используйте `remember-this` для больших заметок и reference-блоков
- используйте `remember-lesson` для повторяющихся инженерных задач
- обязательно добавляйте неудачные попытки в блок `AVOID`, если задача заняла несколько итераций
- перед повторением сложной настройки сначала ищите по памяти
- сначала регистрируйте локальные и бесплатные провайдеры, потом платные как fallback

## Пример: Как Сохранить Дорого Доставшийся Фикс

Если агент добавил провайдера токенов только с третьей попытки, нельзя сохранять только финальные успешные шаги.

Нужно сохранить сразу:

- точную рабочую последовательность
- неправильные попытки и пропуски

Тогда в следующий раз retrieval даст агенту сразу два полезных блока:

- как сделать правильно
- чего делать не нужно

## Ограничения

- Качество памяти всё ещё зависит от того, что именно сохраняется и как хорошо это дистиллируется.
- Роутинг провайдеров уже готов на уровне policy, но ещё не является обязательным путем для всех live LLM-вызовов.
- Telegram polling требует валидного bot token и разрешенного chat id.

## Карта Документации

- [README](../README.md)
- [Memory Policy](./memory-policy.md)
- [English User Guide](./USER_GUIDE.en.md)
