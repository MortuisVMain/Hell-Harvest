"""The in-app console showed the service's English log lines between Russian ones in a Russian interface (live 2026-11-29:
"Synchronized 95 priority games…", "Reward campaigns: 2 to show", "Catalog now comes from Twitch data…"). The frequent
ones are shown in Russian there; the log file keeps the original text."""
import unittest

import console_text as ct


class ConsoleText(unittest.TestCase):
    def ru(self, line):
        return ct.localize(line, russian=True)

    def test_frequent_service_lines_in_russian(self):
        cases = {
            "Catalog now comes from Twitch data: 73 games.": "Каталог из данных Twitch: игр 73.",
            "Reward campaigns: 2 to show": "Кампании наград: показано 2",
            "Synchronized 95 priority games (mode=0) into settings.json": "Очередь сохранена: игр 95",
            "Live Twitch client notified of updated priority games.": "Движок получил обновлённую очередь",
            "Settings updated: 95 priority games, mode=0": "Настройки сохранены: игр в очереди 95",
            "Setting changed: language: English → Русский": "Настройка изменена: language: English → Русский",
            "Dakillzor goes OFFLINE": "Dakillzor вышел из эфира",
            "Genocino goes ONLINE": "Genocino в эфире",
            "Websocket[1] connected.": "Веб-сокет [1] подключён",
            "Websocket[0] connecting...": "Веб-сокет [0]: подключение…",
            "Login successful, user ID: 118872280, login: mortuis_v, client: android": "Вход в Twitch выполнен: mortuis_v (android)",
            "Update check completed: remote=v4.4.5, available=False": "Проверка обновлений: последняя v4.4.5, обновлений нет",
            "Update check completed: remote=v4.4.6, available=True": "Проверка обновлений: последняя v4.4.6, есть обновление",
            "Starting FGC claim run: stores=['epic', 'gog'], headless=True": "Сбор раздач запущен: epic, gog",
            "FGC process terminated with exit code 0": "Сбор раздач завершён (код 0)",
            "Other copies check: 0 dead entries removed, 0 findings left": "Проверка других копий: удалено записей 0, находок 0",
            "copperking314 status has been updated (drops: enabled -> enabled)": "copperking314: статус канала обновлён",
            "[WATCHING] Streamer: iAmDar": "[WATCHING] Стример: iAmDar",
            "card farm continued after the restart": "Фарм карточек продолжен после перезапуска",
            "Farm run started": "Фарм карточек запущен",
            "Scan: 1 games with drops, 0 refund-held": "Игр с карточками: 1, на возврате: 0",
            "Idling Moonlighter 2: The Endless Vault (2350790), 3 drops left": "Фармим Moonlighter 2: The Endless Vault, осталось карточек: 3",
            "Farm run stopped": "Фарм карточек остановлен",
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                self.assertEqual(self.ru(line), expected)

    def test_unknown_lines_and_the_english_interface_are_left_alone(self):
        self.assertEqual(self.ru("Something new happened"), "Something new happened")
        self.assertEqual(ct.localize("Reward campaigns: 2 to show", russian=False), "Reward campaigns: 2 to show")

    def test_the_console_handler_uses_it(self):
        import inspect
        import service_system
        self.assertIn("localize(", inspect.getsource(service_system.LiveLogCaptureHandler.emit))


if __name__ == "__main__":
    unittest.main()
