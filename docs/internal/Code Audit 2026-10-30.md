# Code Audit — Twitch Drops Sentinel v3.3.4 (2026-10-30)

Аудит только на чтение. Шесть профильных агентов (security-sentinel, backend-platform-engineer ×2, windows-desktop-toolsmith, design-craftsman, tdd-guardian) + ruff/tsc/vite/dotnet. Находки с пометкой ✔ перепроверены вручную по коду.

## Базовая линия

| Проверка | Результат |
|---|---|
| `tsc --noEmit` / `vite build` | exit 0 |
| `dotnet build desktop` | 0 ошибок, 1 предупреждение (MSB3277 WindowsBase) |
| `python -m compileall core` | OK |
| `ruff` (F, B, ASYNC, BLE) | 163 замечания; реальные баги — 2× F821 (см. P1) |
| `pytest test_sentinel_suite.py` | **32 passed / 4 failed** — бейдж «24/24» устарел; в CI тесты не запускаются |

## P0 — Безопасность (Critical)

1. ✔ **Локальный API без аутентификации + `Access-Control-Allow-Origin: *`** — `core/sentinel_service.py:525-554`. Любой сайт в браузере пользователя может вызывать `/api/shutdown`, `/api/settings`, `/api/auth/logout`, `/api/updates/apply`, читать `/api/state` (настройки, логи, `oauth_code`). `request.json()` не проверяет Content-Type → `text/plain` POST идёт без preflight. **Фикс:** per-session токен (C# генерирует → env → UI шлёт `X-Sentinel-Token`), allowlist `Origin`/`Host` для HTTP и `/ws`, убрать `*`.
2. ✔ **RCE через апдейтер** — `sentinel_service.py:788-797`, `updater.py:283-333`. `download_url` из тела запроса, любой `http*`, без хеша/подписи → перезапись `core/*.py`/exe. **Фикс:** URL только из собственного ответа GitHub API, https + allowlist хостов, проверка SHA-256/подписи.
3. ✔ **Утечка GitHub-токена** — `updater.py:329-330`: `elif token:` шлёт `Bearer` (в т.ч. из `git credential fill`) на любой хост. **Фикс:** токен только на `api.github.com`, лучше убрать `git credential fill` из пользовательской сборки.
4. ✔ **PowerShell-инъекция в тостах** — `core/gui_headless.py:58-70`: экранируется только ASCII `'`; U+2018/2019 закрывают строку в PS. Имя награды/игры приходит от автора кампании Twitch. **Фикс:** передавать текст через env/base64, не интерполировать.
5. ✔ **`NewWindowRequested` → ShellExecute любой схемы** — `desktop/MainForm.cs:599-607` (`file:`, `search-ms:`, `ms-msdt:` из скрапленных URL раздач). **Фикс:** только `http/https`.
6. **WebView2-мост не проверяет `e.Source`, нет `NavigationStarting`, DevTools включены в релизе** — `MainForm.cs:596, 662-760` (`POWER_ACTION shutdown`). 
7. **UNC-пути в game directories** → утечка NTLM-хеша — `sentinel_service.py:1057-1064`.
8. **`npm install` по caret-диапазонам с lifecycle-скриптами на ПК пользователя** — `giveaways_controller.py:330-347`. **Фикс:** поставлять бандл / `npm ci --ignore-scripts`.
9. **CI supply chain** — `.github/workflows/release.yml`: actions по тегам, `contents: write` на весь workflow, `requirements.txt` без хешей, embed-zip Python без SHA-256.
10. Low: `/api/clipboard/copy` (paste-jacking через CSRF), `shell=True` у `clip.exe`; `cookies.jar` (pickle) и пароли магазинов в `data/config.env` открытым текстом; fallback на `python` из PATH (`MainForm.cs:384`); `_is_updating` вне lock (`updater.py:287`).

## P0 — Риск реальных денег (giveaways_engine)

11. ✔ **Unity: проверка «итог = 0» пропускает платные суммы** — `giveaways_engine/unity.js:227`. Проверено: `Total $0.99`, `Total 20,00 €`, `Итого 1 490 ₽` → `true`. Затем отмечаются все чекбоксы и жмётся оплата. **Фикс:** парсить число из элемента итога, требовать `=== 0`, иначе abort.
12. ✔ **Epic: DLC «requires base game»** — `epic-games.js:248-257`: base game и DLC снова в очередь → бесконечный цикл; платная base game идёт в ветку `Place Order` без проверки цены. Аналогично `fab.js` (все `/listings/` со страницы). **Фикс:** не повторять DLC, пропускать платную base, проверять итог = 0 перед `Place Order`.

> Пока нет строгой проверки суммы — рекомендую временно отключить оформление заказа в Unity/Fab и ветку base game в Epic.

## P1 — Сломанные функции (однострочные фиксы)

13. ✔ `core/inventory.py:264` — `NameError: camp` → **Trophies.md никогда не пополняется** после claim (ошибка глушится). Фикс: `camp = self.campaign.name.replace("|", "/")`.
14. ✔ `core/sentinel_service.py:337` — нет `import shutil` → `config.default.json` не копируется при первом запуске.
15. ✔ `sentinel_service.py:876-877` — `twitch_client._auth` не существует (надо `_auth_state`) → **logout не работает**, токен пишется обратно в cookies.jar.
16. ✔ `core/twitch.py:1611` — `self.is_logged_in` не существует → опрос сундуков channel points никогда не работает.
17. ✔ `sentinel_service.py:455, 464` — mojibake `"Р”Р°С‚Р°"` / `"Р—Р°Р±СЂР°РЅ"` → заголовок таблицы считается трофеем, статус не нормализуется.
18. ✔ `sentinel_service.py:1331-1345` — **Luna countdown не отменяется**: выключение ПК произойдёт, даже если пользователь отключил настройку или появились новые дропы; дефолт `auto_shutdown_on_complete=True` (:314).
19. `sentinel_service.py:678-688` — `handle_claim` при заданном `drop_id` может забрать другой дроп; при неудаче всё равно ставит `is_claimed=True`.
20. `core/giveaways_controller.py:193-197, 225` — любой статус (`failed`, `not_free`, отсутствие статуса) показывается как «claimed».
21. ✔ `giveaways_engine/steam.js:175` — ожидание `#account_pulldown` (есть всегда) + `.catch` → ложное «claimed».
22. `giveaways_engine/itch.js` — regex зависит от порядка атрибутов, на живой странице находит 0 раздач.
23. `giveaways_engine/runner.js` — `resolve(code || 0)` и всегда `process.exit(0)` → ошибки теряются.

## P1 — Надёжность / ресурсы

24. `sentinel_service.py:1366-1390` + `twitch.py:627-641` — при исключении в `_run` старый `Twitch` не закрывается → **N параллельных движков** после N сбоев (дубли watch/GQL).
25. `giveaways_controller.py:367-373` — 30-мин таймаут срабатывает только после EOF stdout → зависший node держит «running» вечно (409 на все запуски); исключение в мониторе обнуляет `_proc` при живом процессе.
26. `MainForm.cs:267-332, 437-443` — watchdog убивает Python, если `/api/state` не ответил за 400 мс, без grace-периода и backoff → каскад рестартов; гонка `_pythonBackendProcess` между UI-потоком и ThreadPool (`Exited`).
27. `websocket.py:125-138` — reconnect без задержки при штатном закрытии → плотный цикл.
28. `sentinel_service.py:409-410` — неатомарная запись `config.json` (+ гонка `_box_art_cache` в `campaigns_fetcher.py`).
29. `sentinel_service.py:722-724` — `sys.exit(0)` внутри задачи → cleanup не выполняется, node/Chromium остаются сиротами.
30. `MainForm.cs:732` — `Application.Restart()` наследует `--minimized` → после «Перезапустить» окно не появляется; гонка мьютекса при рестарте.
31. `MainForm.cs:743-748, 1211-1218` — DDC/CI и WMI синхронно в UI-потоке на каждое движение слайдера яркости; `MainForm.cs:247` — запись `window_state.json` на каждое событие `Move`.
32. `giveaways_controller.py:420-422` — replay SSE по живому deque → `deque mutated during iteration`.
33. `ExitRequest` наследуется от `Exception` и глушится; fire-and-forget `create_task` без сильных ссылок.

## P2 — Frontend (React)

34. ✔ `src/hooks/useSentinelState.ts:5-78, 125-127` — `INITIAL_STATE` с демо-данными (`Mortuis_V`, 8659 дропов, `connected: true`), `connected` никогда не становится `false` → при упавшем движке UI показывает фейковую статистику.
35. `useSentinelState.ts:113-121` — опрос перезаписывает `settings` поверх оптимистичных апдейтов; ошибки POST `/api/settings` глушатся.
36. ✔ `useSentinelState.ts:287-312` — `handleClaimNow` без `return` при `progress < 100` → фейковый трофей + двойной chime.
37. ✔ `src/components/GiveawaysView.tsx:169` — stale closure `logs.length === 0` → каждые 5 с SSE-логи затираются.
38. `LiveDashboard.tsx:120-139` — `boxArtSources` новый массив на каждый рендер → обложки мерцают/перезагружаются каждую секунду.
39. `LiveDashboard.tsx:295-297, 435-442` — неиспользуемый `uptimeSeconds` перерисовывает 2078-строчный компонент каждую секунду; мемоизация `campaigns` не работает.
40. Прочее: гонки поиска (`LiveDashboard.tsx:368-412`, `GameSearchAutocomplete.tsx`), двойной обработчик `FOLDER_SELECTED` (App + SettingsStudio), таймер toast, `LiquidCanvas` 60 fps под `backdrop-blur`, a11y модалок, неон `#3AD29F`/индиго вне палитры Luna 2.0.

## P2 — Тесты

- 4 падения: `test_artifacts` (нет exe/cookies), 2 трофейных теста зависят от порядка, `test_giveaways_hub_integration` требует реальных раздач.
- **Деструктивность:** `ensure_test_service` подключается к любому процессу на :28492 — при запущенном приложении сьют очищает `Trophies.md`, список игр, включает auto-shutdown, blackout, forced_game.
- ~20 из 36 тестов — grep по исходникам, есть тавтологии (L429-436, L314, L62-70, L650).
- Не покрыто: `TimedDrop.claim`, `should_switch`, `apply_update_from_url`, persistence настроек, `start_claim/abort_claim`; JS/TS тестов нет.
- Топ-5 тестов к добавлению: updater (protected paths + zip-slip), claim idempotency, switch priority matrix, settings round-trip + corrupt JSON, giveaways concurrent/abort.

## Статус на 2026-11-05 (код: origin/main 468eb9d)

Статусы получены чтением кода, а не запуском против реальных сервисов (Twitch, Epic, Unity, GitHub). Строки с пометкой «не перепроверялось» перенесены из списка статусов, который передал заказчик; в этой ветке по коду я их заново не открывал. Остальные подтверждены ссылкой на файл. Нумерация та же, что в аудите выше.

| № | Статус | Основание |
|---|---|---|
| 1 | Частично | Проверка Origin и Host есть (`core/sentinel_service.py:580`, `core/local_access.py`); токена на сессию нет, запросы без Origin проходят; у SSE раздач `Access-Control-Allow-Origin: *` (`core/giveaways_controller.py:807`) |
| 2 | Исправлено в ветке (хеш) | Архив сверяется с SHA-256 из дайджеста актива GitHub (`core/updater.py` ~576), хеш и источник закрыты полностью; редирект может вести на любой https-хост, но токен туда не уходит, а хеш проверяется |
| 3 | Частично | Токен только на доверенные хосты (`core/updater.py:525`, `is_trusted_release_url`); `git credential fill` остался (`core/updater.py:170`) |
| 4 | Исправлено в ветке | Текст тоста идёт через окружение, не в код; длина до 256 символов, без управляющих символов (`core/gui_headless.py`, `_toast_text`); гейты `test_toast_text_*` |
| 5 | Исправлено в ветке | В ShellExecute попадает только абсолютный http(s): `ExternalLinkPolicy` (`desktop/DimmerLogic.cs`), `OpenExternalLink` (`desktop/MainForm.cs`); гейт `test_shell_opens_only_checked_web_links` |
| 6 | Исправлено в ветке | DevTools выключены в Release (`DevToolsAllowed()`); `NavigationStarting` отменяет всё, кроме `https://app.sentinel`, http(s) уходит в браузер; сообщения моста с чужим `e.Source` игнорируются (`AppOriginPolicy`, проверка `tools/dimmer_logic_check`). В живом окне WebView2 не проверялось |
| 7 | Не исправлено | Не перепроверялось (UNC-пути в game directories, `core/sentinel_service.py`) |
| 8 | Не исправлено | `npm install` при отсутствии движка остался (`core/giveaways_controller.py:666`) |
| 9 | Не исправлено | Действия подключены по тегам (`@v5`), в `release.yml` `contents: write` на весь workflow (`.github/workflows/release.yml:10`) |
| 10 | Не исправлено | Не перепроверялось (пункты Low: clipboard/CSRF, `clip.exe`, pickle-куки, пароли в `data/config.env`, `python` из PATH) |
| 11 | Исправлено | `giveaways_engine/unity.js` проверяет итог через `src/checkout.js` (`waitForFreeOrder`, `orderTotalState`, строки 236 и 271) |
| 12 | Исправлено в main для Epic и Fab (по проверенному PR #5), на живых магазинах не проверялось | Заказ и «Get» нажимаются только при подтверждённо нулевом итоге, иначе отказ `failed:not-free` или `failed:total-unknown` (`giveaways_engine/src/checkout.js`, `giveaways_engine/src/orders.js`, `epic-games.js`, `fab.js`; карточка `docs/solutions/066`). «Requires base game» ничего не ставит в очередь. Закрытый отказ: бесплатная игра может быть отклонена и тогда забирается вручную. Раньше здесь стояло: «Не исправлено, Epic кладёт базовую игру в очередь и жмёт заказ без проверки итога (`epic-games.js:324-325`), `fab.js` тоже» |
| 13 | Исправлено | `core/inventory.py:253` задаёт `camp` |
| 14 | Исправлено | `import shutil` есть (`core/sentinel_service.py:21`) |
| 15 | Исправлено в ветке | Выход сбрасывает токен, очищает jar сессии независимо от `invalidate()`, удаляет cookies.jar и копию `.backup_state/cookies.jar`; гейты `test_logout_*`. Профильные копии в `data/backups` не трогаются, ответ несёт `note` |
| 16 | Исправлено в ветке | Сундук баллов проверяет `_auth_state._logged_in`, запрос и клейм ограничены 15 с; отчёт о сбое по одному разу на вид; гейт `test_channel_point_chest_*` |
| 17 | Исправлено | Строк с mojibake `Р”Р°С‚Р°` в `core/sentinel_service.py` нет |
| 18 | Исправлено | Обратный отсчёт пересчитывается каждую секунду (`core/auto_shutdown.py`, `next_countdown`) |
| 19 | Не исправлено | Не перепроверялось (`handle_claim`, `core/sentinel_service.py`) |
| 20 | Исправлено в main (PR #5) | `owned_status` в `core/giveaways_controller.py` учитывает только `claimed`, `existed` и `manual`; отказ (`failed:not-free`), сбой, пропуск и неизвестный статус больше не показываются как полученные, поэтому счётчик может уменьшиться. Запись без ключа `status` (старый движок) по-прежнему считается полученной. Гейт `test_no_order_without_a_confirmed_free_total` |
| 21 | Не исправлено | Не перепроверялось (`giveaways_engine/steam.js`) |
| 22 | Не исправлено | Не перепроверялось (`giveaways_engine/itch.js`) |
| 23 | Частично | `giveaways_engine/runner.js:179` по-прежнему `resolve(code \|\| 0)` |
| 24 | Не исправлено | Не перепроверялось (старый `Twitch` при исключении в `_run`) |
| 25 | Частично | Не перепроверялось (таймаут раздач) |
| 26 | Не исправлено | Не перепроверялось (watchdog в `desktop/MainForm.cs`) |
| 27 | Не исправлено | Не перепроверялось (`core/websocket.py`) |
| 28 | Частично | Не перепроверялось (запись `config.json`) |
| 29 | Частично | `sys.exit(0)` внутри задачи остался (`core/sentinel_service.py:908`) |
| 30 | Частично | Не перепроверялось (`Application.Restart()` и `--minimized`) |
| 31 | Частично | Не перепроверялось (DDC/CI и WMI в UI-потоке) |
| 32 | Не исправлено | Не перепроверялось (replay SSE по живому deque) |
| 33 | Не исправлено | Не перепроверялось (`ExitRequest`, fire-and-forget `create_task`) |
| 34 | Исправлено | `INITIAL_STATE` стартует с `connected: false` (`src/hooks/useSentinelState.ts:7`) |
| 35 | Частично | Не перепроверялось (опрос перезаписывает `settings`) |
| 36 | Не исправлено | `handleClaimNow` при `progress < 100` показывает сообщение без `return` и создаёт трофей (`src/hooks/useSentinelState.ts:315-319`) |
| 37 | Не исправлено | Условие `logs.length === 0` в замыкании остаётся (`src/components/GiveawaysView.tsx:154`) |
| 38 | Исправлено | `boxArtSources` в `src/components/LiveDashboard.tsx` больше не встречается |
| 39 | Частично | Не перепроверялось (`uptimeSeconds` и мемоизация в `LiveDashboard.tsx`) |
| 40 | Не исправлено | Не перепроверялось (гонки поиска, двойной `FOLDER_SELECTED`, a11y, палитра) |

## Перепроверка 2026-12-02 (код: origin/main b89b269, v4.4.7; ветка fix/audit-2026-10-30-recheck)

Перепроверены по текущему коду все пункты со статусом «Не исправлено» и «Частично» из таблицы выше; таблица выше не менялась. «Исправлено в ветке» означает: сначала падающий тест, затем фикс. На живых магазинах, Twitch и железе (DDC/CI) не проверялось.

| № | Статус | Основание |
|---|---|---|
| 7 | Исправлено в ветке | `is_network_path` (`core/game_scanner.py`): UNC-путь (`\\host\share`, `//host/share`, `\\?\UNC\`) отклоняется в `/api/game-directories/add` с 400 до любого обращения к ФС и пропускается при сканировании; тест `core/test_network_paths.py`. Подключённый сетевой диск (`Z:`) не распознаётся |
| 8 | Исправлено в ветке | При наличии `package-lock.json` движок ставится через `npm ci --no-audit --no-fund --ignore-scripts` (в lock нет пакетов с install-скриптами), `npm install` только без lock (`npm_install_argv`, `core/giveaways_controller.py`); тест `core/test_npm_argv.py`. Chromium по-прежнему ставится явным `patchright install` |
| 9 | Исправлено в ветке (частично) | `actions/*` закреплены по SHA коммита с комментарием тега; в `release.yml` на уровне workflow `contents: read`, `contents: write` только у job `release`. Встроенный Python уже сверяется по SHA-256 (`tools/setup_portable_runtime.py`). Осталось: `requirements.txt` без хешей (нужен lock через `pip-compile --generate-hashes`) |
| 10 | Частично | Исправлено в ветке: `shell=True` у `clip.exe` убран (`core/test_clipboard_no_shell.py`); проверка и установка `_is_updating` под `self._lock` (`core/test_updater_guard.py`). Уже было исправлено: `/api/clipboard/copy` закрыт проверкой Origin/Host/токена. Не стоит менять: `cookies.jar` защищён DPAPI, pickle читается только после DPAPI-расшифровки; пароли магазинов в `data/config.env` пользователь пишет сам (код их не пишет); `python` из PATH остаётся последним запасным вариантом, когда встроенный рантайм не найден, и это видно в диагностике (`desktop/ServiceDiagnostics.cs`) |
| 19 | Исправлено в ветке | С `drop_id` забирается только этот дроп; отказ Twitch больше не ставит `is_claimed=True`, ответ несёт `success: false` и `message`; тест `core/test_manual_claim.py` |
| 21 | Исправлено в ветке | После «Add to Account» ждём модалку, заново открываем страницу приложения и ставим `claimed` только при `.game_area_already_owned`, иначе `failed` (`giveaways_engine/steam.js`); тест `tools/engine_tests/steam_claim_verify.test.mjs` |
| 22 | Исправлено в ветке | Подтверждено на живой странице 2026-12-02: у ссылки другой порядок атрибутов (`data-action` первым), а бирка скидки стоит до заголовка, поэтому старый regex связывал заголовок с биркой следующей карточки. Новый разбор по карточкам `data-game_id` (`giveaways_engine/src/itch_parse.js`); тест `tools/engine_tests/itch_parse.test.mjs` с фикстурой |
| 23 | Не стоит менять | Сбой магазина передаётся последней строкой журнала (`[SENTINEL] ✕ Сбор завершился с ошибкой`), потому что conhost прячет код выхода; код 0 закреплён гейтами `test_engine_installs_itself_for_a_scheduled_run` и `test_giveaways_browser_choice_in_the_runner_and_engine`. Сбой установки движка и сбой запуска по-прежнему дают код 1 |
| 24 | Исправлено | `_shutdown_crashed_client` закрывает упавший клиент (`core/sentinel_service.py`, `_run`); тест `core/test_engine_client_shutdown.py` |
| 25 | Исправлено в ветке | Потолок 30 мин уже накрывал цикл вывода. Добавлено: при неожиданной ошибке монитора процесс останавливается через `abort_claim()`, а ссылка `_proc` не обнуляется, пока процесс жив и остановить его не удалось; тест `core/test_monitor_process.py` |
| 26 | Исправлено | `desktop/BackendRestartPolicy.cs`: 60 с на старт, 4 промаха подряд до рестарта, пауза после быстрых падений; `Exited` переводится в UI-поток (`PostBackendExit`) |
| 27 | Исправлено в ветке | После штатного закрытия перед новым подключением всегда пауза; backoff сбрасывается, только если соединение прожило 30 с (`core/websocket.py`); тест `core/test_ws_backoff.py` |
| 28 | Исправлено (для `config.json`) | `atomic_write_json` и `save_transaction` (`core/sentinel_service.py`). `_box_art_cache` в `core/campaigns_fetcher.py` пишется не атомарно; файл ведёт другая сессия, здесь не трогался |
| 29 | Частично, исправлено в ветке | `_delayed_stop` теперь дожидается `Twitch.shutdown()` (куки, сессия) до `sys.exit(0)`; тест `core/test_delayed_stop.py`. `sys.exit` внутри задачи оставлен: механизма штатной остановки цикла нет |
| 30 | Исправлено | Перезапуск идёт новым процессом с `--restarted` без `--minimized`, мьютекс ждётся до 12 с (`desktop/RestartHandoff.cs`, `desktop/Program.cs`) |
| 31 | Частично | `window_state.json` пишется с задержкой 500 мс (`desktop/WindowSaveDebounce.cs`), запись яркости в железо отложена и вне UI-потока (`BrightnessDebouncer`). Осталось: обработчик `SET_BRIGHTNESS` на каждое сообщение слайдера заново перечисляет мониторы (`GetHardwareMonitors`, DDC/CI + WMI) в `desktop/MainForm.cs`; нужна проверка на железе, в этой ветке не менялось |
| 32 | Исправлено в ветке | Повтор логов в SSE идёт по копии `list(self._log_buffer)`; тест в `core/test_giveaways_sse.py` |
| 33 | Частично, исправлено в ветке | Задачи без ссылки (`core/websocket.py` ×2, монитор раздач) запускаются через `spawn()` (`core/utils.py`): сильная ссылка и лог ошибки; тест `core/test_spawn.py`. `ExitRequest` от `Exception` оставлен: это штатный сигнал выхода, смена базового класса задела бы другие `except Exception` |
| 35 | Исправлено в ветке | Ошибки POST уже показывались с откатом. Добавлено: пока сохранение ключа в полёте, пришедший снимок не перетирает его значение (`mergeIncomingSettings`, `src/utils/settingsMerge.mjs`); тест `tools/engine_tests/settings_merge.test.mjs` |
| 36 | Исправлено в ветке | `return` после сообщения «Дроп еще фармится» (`src/hooks/useSentinelState.ts`); обработчик сейчас ни один компонент не вызывает |
| 37 | Исправлено в ветке | `setLogs(prev => prev.length === 0 ? state.recentLogs : prev)` (`src/components/GiveawaysView.tsx`) |
| 39 | Исправлено | `uptimeSeconds` в `src/` нет, ежесекундного таймера в `LiveDashboard.tsx` нет, `queueCampaigns` мемоизирован |
| 40 | Частично, исправлено в ветке | Исправлено: папка добавляется одним запросом (только `SettingsStudio.tsx`, отменённый выбор не добавляет), таймер toast сбрасывается, устаревшие ответы поиска отбрасываются (`LiveDashboard.tsx`, `GameSearchAutocomplete.tsx`); тест `tools/engine_tests/audit_recheck_ui.test.mjs`. Уже было: фокус и Escape в модалках (`useModalFocus`), пауза `LiquidCanvas` в фоне, индиго нет. Не стоит менять: `#3AD29F` это токен `--led-mint` (`src/index.css`); ограничение fps у `LiquidCanvas` без профилирования |
