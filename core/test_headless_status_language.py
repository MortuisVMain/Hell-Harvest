"""The engine status lines follow the interface language. They were hard-coded in Russian, so an English interface showed
"Анализ стримов…", "Подключен к трансляции стримера…" between English lines (live 2026-11-29)."""
import logging
import unittest
from types import SimpleNamespace

from gui_headless import STATE_BRIDGE, HeadlessChannels, HeadlessStatus
from translate import _

CASES = {
    "idle": ("Режим ожидания: поиск стримов для приоритетных игр", "Idle: looking for streams of the queued games"),
    "fetching inventory": ("Синхронизация инвентаря наград Twitch...", "Syncing the Twitch drops inventory..."),
    "fetching campaigns": ("Загрузка доступных Twitch Drops кампаний...", "Loading the available Twitch Drops campaigns..."),
    "cleaning up": ("Анализ стримов: фильтрация каналов с дропами...", "Analysing streams: keeping the channels with drops..."),
    "gathering": ("Поиск активных онлайн-стримеров...", "Looking for live streamers..."),
    "switching": ("Переключение на лучший активный стрим...", "Switching to the best live stream..."),
}


class StatusFollowsTheLanguage(unittest.TestCase):
    def setUp(self):
        self.addCleanup(_.set_language, _.current)

    def status(self, raw, language):
        _.set_language(language)
        with self.assertLogs("TwitchDrops.HeadlessGUI", level=logging.INFO):
            HeadlessStatus().update(raw)
        return STATE_BRIDGE.status_text

    def test_each_status_in_russian_and_in_english(self):
        for raw, (ru, en) in CASES.items():
            with self.subTest(raw=raw):
                self.assertEqual(self.status(raw, "Русский"), ru)
                self.assertEqual(self.status(raw, "English"), en)

    def test_the_watching_line_too(self):
        logs = []
        orig = STATE_BRIDGE.add_log
        STATE_BRIDGE.add_log = lambda level, text: logs.append(text)
        self.addCleanup(setattr, STATE_BRIDGE, "add_log", orig)
        chans = object.__new__(HeadlessChannels)
        for language, expected in (("English", "Connected to the stream of Dakillzor"), ("Русский", "Подключен к трансляции стримера: Dakillzor")):
            _.set_language(language)
            with self.assertLogs("TwitchDrops.HeadlessGUI", level=logging.INFO):
                chans.set_watching(SimpleNamespace(name="Dakillzor"))
            self.assertEqual(logs[-1], expected)


if __name__ == "__main__":
    unittest.main()
