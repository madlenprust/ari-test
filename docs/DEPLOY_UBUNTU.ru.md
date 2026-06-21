# Ubuntu Alpha Deploy

Это минимальный alpha-сценарий для запуска Ari на Ubuntu как пользовательского always-on сервиса.

Базовое допущение здесь такое: машина в большинстве случаев почти чистая. Пользователь не должен руками заранее ставить Python-инструменты, OCR helpers или systemd user units.

## Что запускается

- `ari-telegram.service`
  Держит Telegram long polling и команды пользователя.
- `ari-worker.service`
  Исполняет задачи из очереди и присылает итоговые ответы в Telegram.
- `ari-watchdog.service`
  Следит за heartbeat и даёт лёгкий внешний мониторинг.

В этой alpha-схеме Telegram принимает задачи, worker их исполняет и возобновляет, а watchdog остаётся лёгким наблюдателем. У Telegram-сервиса выключены `inline_execution` и `resume_jobs`, чтобы не было дублирующего исполнения.

Теперь установщик также ставит OCR и document helpers для knowledge-ingest из Telegram:

- `tesseract-ocr`
- `tesseract-ocr-rus`
- `poppler-utils`

## Установка

Для почти чистой Ubuntu теперь самый простой путь такой:

```bash
curl -fsSL https://raw.githubusercontent.com/madlenprust/Ari/main/deploy/ubuntu/bootstrap-alpha.sh | bash
```

Этот bootstrap сам ставит минимальные стартовые пакеты, клонирует или обновляет репозиторий в `~/Ari`, а потом запускает обычный installer Ari.

Если репозиторий уже лежит локально, можно по-прежнему запускать installer прямо из корня repo:

Из корня репозитория:

```bash
chmod +x deploy/ubuntu/install-alpha.sh
./deploy/ubuntu/install-alpha.sh
```

Скрипт:

- запускается одной командой и, если данных не хватает, открывает интерактивный setup wizard
- создаёт виртуальное окружение в `~/.local/share/ari-agent/venv`
- ставит недостающие Ubuntu-зависимости, нужные самому Ari
- ставит `dbus-user-session`, чтобы `systemctl --user` чаще сразу работал на свежей Ubuntu
- ставит Ari в editable mode
- создаёт `~/.config/ari-agent/ari.env`, если файла ещё нет
- даёт выбор: `подключить Telegram сейчас` или `пропустить пока`
- спрашивает Telegram bot token и admin chat id только если выбран Telegram-сценарий
- может сразу предложить пресеты провайдеров
- рендерит user systemd unit-файлы в `~/.config/systemd/user/`
- делает `systemctl --user daemon-reload`
- по умолчанию сразу поднимает сервисы

Важный текущий default:

- настройка провайдеров при первой интерактивной установке теперь опциональна и по умолчанию пропускается
- никакие API key не запрашиваются, пока пользователь сам явно не выберет пресет провайдера
- для совсем тихого первого прохода можно запустить `./deploy/ubuntu/install-alpha.sh --no-telegram --no-providers`

Если установка идёт на свежем Ubuntu-сервере по SSH, `systemctl --user` в текущей shell-сессии всё равно может быть ещё недоступен даже после установки пакетов. Теперь installer не падает на этом месте: он заканчивает установку, сохраняет все файлы и печатает точные команды, которые нужно выполнить после переподключения или после первого нормального login-сеанса пользователя.

Если Telegram пока пропущен, Ari всё равно ставится локально и уже доступен через CLI. В этом сценарии installer включает только worker/watchdog, а Telegram можно подключить позже командой:

```bash
ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker
```

В этом сценарии `./deploy/ubuntu/smoke-test.sh` теперь сам понимает, что Telegram ещё не подключён, пропускает проверки `ari-telegram.service` и фокусируется на локальном runtime worker/watchdog.

Wizard может предложить включить lingering сразу. Если пропустил, включи его один раз вручную:

```bash
sudo loginctl enable-linger "$USER"
```

## Настройка

Теперь рекомендуемый путь такой:

```bash
./deploy/ubuntu/install-alpha.sh
```

Если захочешь заранее заполнить значения без wizard, всё ещё можно использовать флаги скрипта или прямые CLI-команды вроде:

```bash
./deploy/ubuntu/install-alpha.sh --provider gemini-free --gemini-api-key <key>
ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker
```

Итоговые значения хранятся в:

```bash
~/.config/ari-agent/ari.env
```

Installer также создаёт CLI-шим по пути:

```bash
~/.local/bin/ari
```

Если в текущей shell-сессии команда `ari` ещё не видна, можно запускать её прямо по этому пути или один раз добавить `~/.local/bin` в `PATH`.

## Запуск

Installer сам запускает сервисы, если ты не передал `--no-start`.

## Проверка

```bash
systemctl --user status ari-telegram.service
systemctl --user status ari-worker.service
systemctl --user status ari-watchdog.service
journalctl --user -u ari-telegram.service -n 100 --no-pager
journalctl --user -u ari-worker.service -n 100 --no-pager
journalctl --user -u ari-watchdog.service -n 100 --no-pager
```

Если Telegram ещё не подключён, до команды `ari telegram-connect` или `ari setup` достаточно смотреть только `ari-worker.service` и `ari-watchdog.service`.

Теперь `ari doctor` также проверяет:

- существует ли `~/.config/ari-agent/ari.env`
- существуют ли user systemd unit-файлы
- похоже ли, что lingering включён
- выглядят ли три user service как active, enabled, inactive или missing

## Текущее alpha-ограничение

Команды паузы и остановки теперь пытаются прервать и уже идущую shell-команду. Если это не удаётся, они всё равно срабатывают на ближайшей безопасной границе шага.
