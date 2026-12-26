# 1C MCP Toolkit

Набор **MCP-серверов** для разработки на платформе **1С:Предприятие**.  
Позволяет агенту (Cursor и аналоги) и разработчику работать с конфигурацией и справкой API без ручного щёлканья в Конфигураторе на каждый шаг.

Репозиторий: [Adam-Rubinstein/1C_mcp](https://github.com/Adam-Rubinstein/1C_mcp)

## Что это такое

MCP (Model Context Protocol) — способ подключить к ИИ-редактору внешние «инструменты».  
В этом репозитории инструменты заточены под 1С:

- найти метод или тип в **справке платформы** (синтакс-помощник из `shcntx_ru.hbk`);
- **точечно выгрузить** объекты конфигурации из информационной базы в файлы (`src/cf`, `src/cfe`);
- **точечно загрузить** изменённые XML/BSL обратно в базу;
- искать по уже выгруженным файлам, гонять простой code-review, дергать COM и т.д.

Секреты (пути к базам, пароли, токены) **не хранятся в git** — только в локальном `.env` и настройках Cursor.

## Какие серверы входят

| Пакет | Зачем |
|-------|--------|
| **1c-platform** | Справка по API платформы: `search`, `info`, `getMember`, `getMembers`, `getConstructors` (чистый Python, читает HBK) |
| **1c-dump** | Частичная выгрузка; WORK locked baseline receipt; `reapply_stash` three-way |
| **1c-load** | Частичная загрузка: WORK pre-load hash/deletion gate + обязательный post-load dump |
| **1c-storage** | `storage_lock`/unlock/verified commit, history report/export; `storage_get` запрещён в automated WORK |
| **1c-com** | Данные ИБ через COM: `com_get` / `com_write` / `com_post` (WORK). Сессия закрывается после каждого tool |
| **1c-files** | Поиск и чтение по каталогам выгрузки (`REPO_CF` / `REPO_CFE`) |
| **1c-review** | Чеклист по BSL (паттерны из YAML) |
| **1c-journal** | Журнал регистрации через COM (best effort) |
| **1c-debug** | Клиент к HTTP-отладчику (`dbgs`); без сервера отладки честно пишет, что недоступен |
| **1c-bsl** | Статус/подсказка по BSL Language Server (сам LS ставится отдельно) |

Общий код: `packages/shared/onec_mcp_shared/`.

## Две информационные базы (рекомендуемый цикл)

Типичная схема на рабочей станции:

| Роль | Переменная | Назначение |
|------|------------|------------|
| **DEV** | `ONEC_IB_DEV` | Песочница (часто копия без хранилища). Сюда dump/load для проверки |
| **WORK** | `ONEC_IB_WORK` | Рабочая база (часто с хранилищем). Load только когда вы готовы |

По умолчанию dump и load идут в **dev**. В **work** обязательная цепочка:

1. `storage_get` → aligned marker  
2. `dump_objects(target=work)` → точечный патч  
3. `storage_lock` только нужных объектов (**не** весь `Document.X` ради одной Form)  
4. `load_objects(..., confirm=true, storage_aligned=true, storage_captured=true)`  

Без marker / без lock receipt load в WORK **отклоняется**. Bare `Document.X` / `Catalog.X` в lock/load — **отказ**, пока не `confirm_parent_object=true` (инцидент 1286).

**Состав объектов:** в `objects` только то, что относится к **текущей задаче**. Не тащить «связанные» справочники/расширения без явной просьбы пользователя (агентское правило в репозитории Estet: `1c-mcp-ib-targets`).

### Монополия Конфигуратора

Точечный dump/load запускает **пакетный Конфигуратор** (`1cv8 DESIGNER`). На **файловой** ИБ второй Конфигуратор к той же базе не подключится.

- Правки только в файлах `src/cf` — монополия **не нужна**.
- Load в **dev**, пока вы сидите в Конфигураторе на **work** — обычно **ок**.
- Load в **ту же** базу, где открыт Конфигуратор — `manage_session=true`: сервер **закроет только эту ИБ**, зальёт, и на **work** снова откроет **Конфигуратор**: `1cv8 DESIGNER /IBName` + имя ИБ (два argv) + `ONEC_USER_WORK`. Не сырой `/F`, не `/AppAutoCheckMode`, не один argv `/IBName"…"`.
- **Не** поднимать DEV (InfoBase2) пользователю — это песочница агента.
- Optional `ONEC_STORAGE_*` — explicit `/ConfigurationRepository*` on reopen.
- **Adopted UUID gate:** before `load_prepare_work` / `load_objects`, MCP compares cfe `ExtendedConfigurationObject` to main CF Attribute `uuid`. Mismatch → refuse load (`fix_adopted_uuids`). Do not invent UUIDs; load **main** CF first for new Adopted attrs.
- **Configuration root / Ext gate (5318):** never load `Configuration.xml` from git/`REPO_CF`. Never load **main** Configuration **without** required `Ext/` (wipes HomePage/CI on the IB). A new empty extension dump may have no `Ext/` and only a few ChildObjects — that is valid. New object → `prepare_new_main_object` (dump root+Ext from same IB → staging). Ext wiped → `restore_configuration_ext`. Load listFile must use `Configuration.xml`. Dump of **main** Configuration without Ext → `fix_configuration_ext_incomplete`.

Если объекты в **хранилище** не захвачены, load вернёт `objectsToCapture` — не «тихий» успех.

## Быстрый старт

```bat
cd C:\Tools\1C_mcp
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
notepad .env
python scripts\smoke_test.py
python scripts\smoke_test.py --live-ib
```

В Cursor — пример [`mcp.json.example`](mcp.json.example): все серверы через

`python scripts/run_server.py <platform|dump|load|…>`

и переменные окружения из `.env`.

Описания MCP tools держите **короткими**: длинный docstring у одного tool может привести к тому, что Cursor **отбросит другой** tool из каталога (UI «2» при Python «3»). Health-tool: `load_health`. После смены tools bump `MCP_LOAD_REV` в `mcp.json`. Подробнее: [docs/AGENT_SETUP.md](docs/AGENT_SETUP.md) § Cursor catalog.

### Важные переменные

См. [`.env.example`](.env.example): `ONEC_BIN`, `ONEC_PLATFORM_PATH`, `ONEC_IB_DEV`, `ONEC_IB_WORK`, `ONEC_USER`, `ONEC_PASSWORD`, `ONEC_EXTENSION`, `REPO_CF`, `REPO_CFE`, опционально `ONEC_STORAGE_PATH` / `ONEC_STORAGE_USER` / `ONEC_STORAGE_PASSWORD`.

## Примеры

**Выгрузка одного документа из dev:**

`dump_objects(objects=["Document.МойДокумент"], target="dev", merge_into_repo=true)`

**Загрузка в песочницу:**

`load_objects(objects=["Document.МойДокумент"], confirm=true, target="dev")`

**Загрузка в work (сначала захват в хранилище):**

1. `storage_get(objects=[...])` — обязателен  
2. `dump_objects(target=work)` → патч  
3. `storage_lock` только Form/Module задачи задачи (`Document.X.Form.Y`, не `Document.X`)  
4. `load_objects(..., confirm=true, storage_aligned=true, storage_captured=true, target="work", manage_session=true, force_close=true)`

(на work `reopen_designer` по умолчанию true; `ONEC_STORAGE_*` обязательны)

**Справка платформы:**

`search("Запрос")` → `info(name="Запрос", type="type")`

## Безопасность

- Не публикуйте `.env` и `mcp.json` с паролями/токенами.
- HTTP/SSE с `MCP_TOKEN` — только в доверенной сети; для рабочей станции удобнее **stdio**.
- MCP с доступом к ИБ = доступ к конфигурации и (через COM) к данным. Не открывайте это в интернет без авторизации.

## Документация

- [docs/GUIDE.md](docs/GUIDE.md) — подробности оператора
- [docs/AGENT_SETUP.md](docs/AGENT_SETUP.md) — чеклист настройки агентом

## Лицензия

См. файл `LICENSE` в корне репозитория.
