"""Russian text for the frequent English service log lines shown in the in-app console. The log file keeps the original;
only the console line follows a Russian interface. A line that matches nothing is shown as it is."""
import re

_RULES: list[tuple[re.Pattern[str], str]] = [(re.compile(p), r) for p, r in (
    (r"^Catalog now comes from Twitch data: (\d+) games\.$", r"Каталог из данных Twitch: игр \1."),
    (r"^Reward campaigns: (\d+) to show$", r"Кампании наград: показано \1"),
    (r"^Synchronized (\d+) priority games \(mode=\d+\) into settings\.json$", r"Очередь сохранена: игр \1"),
    (r"^Live Twitch client notified of updated priority games\.$", "Движок получил обновлённую очередь"),
    (r"^Settings updated: (\d+) priority games, mode=\d+$", r"Настройки сохранены: игр в очереди \1"),
    (r"^Setting changed: (.+)$", r"Настройка изменена: \1"),
    (r"^(\S+) goes OFFLINE$", r"\1 вышел из эфира"),
    (r"^(\S+) goes ONLINE$", r"\1 в эфире"),
    (r"^Websocket\[(\d+)\] connected\.$", r"Веб-сокет [\1] подключён"),
    (r"^Websocket\[(\d+)\] connecting\.\.\.$", r"Веб-сокет [\1]: подключение…"),
    (r"^Websocket\[(\d+)\] stopped\.$", r"Веб-сокет [\1] остановлен"),
    (r"^Login successful, user ID: \d+, login: (\S+), client: (\w+)$", r"Вход в Twitch выполнен: \1 (\2)"),
    (r"^Update check completed: remote=(\S+), available=False$", r"Проверка обновлений: последняя \1, обновлений нет"),
    (r"^Update check completed: remote=(\S+), available=True$", r"Проверка обновлений: последняя \1, есть обновление"),
    (r"^FGC process terminated with exit code (-?\d+)$", r"Сбор раздач завершён (код \1)"),
    (r"^Other copies check: (\d+) dead entries removed, (\d+) findings left$", r"Проверка других копий: удалено записей \1, находок \2"),
    (r"^(\S+) status has been updated \(drops: \w+ -> \w+\)$", r"\1: статус канала обновлён"),
    (r"^\[WATCHING\] Streamer: (.+)$", r"[WATCHING] Стример: \1"),
    (r"^card farm continued after the restart$", "Фарм карточек продолжен после перезапуска"),
    (r"^the card farm stopped too long ago to continue by itself$", "Фарм карточек остановлен давно: сам не продолжается"),
    (r"^Farm run started$", "Фарм карточек запущен"),
    (r"^Farm run stopped$", "Фарм карточек остановлен"),
    (r"^Scan: (\d+) games with drops, (\d+) refund-held$", r"Игр с карточками: \1, на возврате: \2"),
    (r"^Idling (.+) \(\d+\), (\d+) drops left$", r"Фармим \1, осталось карточек: \2"),
    (r"^Playtime phase finished$", "Фаза набора часов закончена"),
    (r"^Achievements run stopped$", "Выдача достижений остановлена"),
    (r"^Achievements run finished: (\d+) unlocked$", r"Выдача достижений закончена: получено \1"),
)]
_CLAIM_RUN = re.compile(r"^Starting FGC claim run: stores=\[(.*?)\], headless=\w+$")


def localize(line: str, russian: bool) -> str:
    if not russian:
        return line
    run = _CLAIM_RUN.match(line)
    if run:
        return "Сбор раздач запущен: " + ", ".join(s.strip(" '\"") for s in run.group(1).split(",") if s.strip())
    for pattern, replacement in _RULES:
        if pattern.match(line):
            return pattern.sub(replacement, line)
    return line
