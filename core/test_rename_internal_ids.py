"""ADR 007: the exe, autostart value and giveaways task were renamed to Hell Harvest; the legacy names keep working,
and a folder with an old uninstaller keeps them until a new setup runs."""
import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app_ids
import giveaways_controller as gc
import service_system as ss
import updater
from updater import RollbackRecorder, apply_rollback, check_and_apply_pending_exe_update, rollback_info


class TempDir(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="rename_ids_"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def touch(self, *names, data=b"x"):
        for name in names:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(data)


class AppIds(TempDir):
    def test_portable_folder_without_uninstaller_uses_new_names(self):
        self.assertFalse(app_ids.keeps_legacy_ids(self.root))
        self.assertEqual((app_ids.run_value(self.root), app_ids.task_prefix(self.root)), ("HellHarvest", "HellHarvestGiveaways"))

    def test_uninstaller_without_marker_keeps_legacy_names(self):
        self.touch("unins000.exe", "unins000.dat")
        self.assertTrue(app_ids.keeps_legacy_ids(self.root))
        self.assertEqual((app_ids.run_value(self.root), app_ids.task_prefix(self.root)), ("TwitchDropsSentinel", "FreeGamesClaimerStudio"))

    def test_uninstaller_with_marker_uses_new_names(self):
        self.touch("unins000.exe", "uninstall-ids.txt")
        self.assertFalse(app_ids.keeps_legacy_ids(self.root))
        self.assertEqual(app_ids.run_value(self.root), "HellHarvest")

    def test_exe_path_order(self):
        self.assertEqual(app_ids.exe_path(self.root), self.root / "HellHarvest.exe", "nothing exists: the new name")
        self.touch("TwitchDropsSentinel.exe")
        self.assertEqual(app_ids.exe_path(self.root), self.root / "TwitchDropsSentinel.exe")
        self.touch("HellHarvest.exe")
        self.assertEqual(app_ids.exe_path(self.root), self.root / "HellHarvest.exe", "the new name wins over the legacy one")

    def test_exe_path_dev_fallback_comes_after_both_root_names(self):
        self.touch("desktop/publish/HellHarvest.exe")
        self.assertEqual(app_ids.exe_path(self.root), self.root / "HellHarvest.exe")
        self.assertEqual(app_ids.exe_path(self.root, publish_fallback=True), self.root / "desktop" / "publish" / "HellHarvest.exe")
        self.touch("TwitchDropsSentinel.exe")
        self.assertEqual(app_ids.exe_path(self.root, publish_fallback=True), self.root / "TwitchDropsSentinel.exe")


class PendingExeUpdate(TempDir):
    def swap(self):
        with mock.patch.object(updater, "PROJECT_DIR", self.root):
            return check_and_apply_pending_exe_update()

    def test_new_name_replaces_a_running_exe(self):
        self.touch("HellHarvest.exe", data=b"old")
        self.touch("HellHarvest.update", data=b"new")
        self.assertTrue(self.swap())
        self.assertEqual((self.root / "HellHarvest.exe").read_bytes(), b"new")
        self.assertEqual((self.root / "HellHarvest.exe.old").read_bytes(), b"old")
        self.assertFalse((self.root / "HellHarvest.update").exists())

    def test_legacy_name_is_swapped_into_the_new_exe(self):
        self.touch("TwitchDropsSentinel.update", data=b"new")
        self.assertTrue(self.swap())
        self.assertEqual((self.root / "HellHarvest.exe").read_bytes(), b"new")
        self.assertFalse((self.root / "TwitchDropsSentinel.update").exists())

    def test_both_present_applies_the_new_one_and_drops_the_legacy_file(self):
        self.touch("HellHarvest.update", data=b"new-name")
        self.touch("TwitchDropsSentinel.update", data=b"legacy-name")
        with mock.patch.object(updater, "logger") as log:
            self.assertTrue(self.swap())
        self.assertEqual((self.root / "HellHarvest.exe").read_bytes(), b"new-name")
        self.assertFalse((self.root / "TwitchDropsSentinel.update").exists())
        self.assertTrue(any("legacy" in str(call) for call in log.info.call_args_list))

    def test_a_folder_that_still_has_the_legacy_exe_keeps_that_name(self):
        self.touch("TwitchDropsSentinel.exe", data=b"old")
        self.touch("HellHarvest.update", data=b"new")
        self.assertTrue(self.swap())
        self.assertEqual((self.root / "TwitchDropsSentinel.exe").read_bytes(), b"new")
        self.assertEqual((self.root / "TwitchDropsSentinel.exe.old").read_bytes(), b"old")
        self.assertFalse((self.root / "HellHarvest.exe").exists())

    def test_nothing_pending_changes_nothing(self):
        self.assertFalse(self.swap())


class RollbackAcrossTheRename(TempDir):
    def setUp(self):
        super().setUp()
        self.rb, self.skip = self.root / "data" / "rollback", self.root / "data" / "skip.json"

    def record_legacy_exe_update(self):
        self.touch("TwitchDropsSentinel.exe", data=b"old")
        rec = RollbackRecorder(self.root, self.rb)
        rec.before_write(self.root / "TwitchDropsSentinel.exe")
        rec.finish("4.4.0", "4.5.0")

    def test_either_update_name_saves_the_exe_of_the_folder(self):
        for name in ("HellHarvest.update", "TwitchDropsSentinel.update"):
            self.touch("HellHarvest.exe", data=b"cur")
            rec = RollbackRecorder(self.root, self.rb)
            rec.before_write(self.root / name)
            self.assertEqual(rec.saved, ["HellHarvest.exe"], name)

    def test_update_name_maps_to_the_legacy_exe_in_a_legacy_folder(self):
        self.touch("TwitchDropsSentinel.exe", data=b"cur")
        rec = RollbackRecorder(self.root, self.rb)
        rec.before_write(self.root / "HellHarvest.update")
        self.assertEqual(rec.saved, ["TwitchDropsSentinel.exe"])

    def test_rollback_crossing_the_rename_is_blocked_and_changes_no_file(self):
        self.record_legacy_exe_update()
        self.touch("HellHarvest.exe", data=b"new")  # the folder now runs the new name
        (self.root / "TwitchDropsSentinel.exe").unlink()
        self.assertIsNone(rollback_info(self.rb / "manifest.json", self.root))
        ok, message = apply_rollback(self.root, self.rb, self.skip)
        self.assertFalse(ok)
        self.assertIn("переименован", message)
        self.assertFalse((self.root / "TwitchDropsSentinel.exe").exists())
        self.assertEqual((self.root / "HellHarvest.exe").read_bytes(), b"new")
        self.assertTrue((self.rb / "manifest.json").exists())
        self.assertFalse(self.skip.exists())

    def test_legacy_folder_rolls_back_normally(self):
        self.record_legacy_exe_update()
        self.touch("TwitchDropsSentinel.exe", data=b"new")
        self.assertIsNotNone(rollback_info(self.rb / "manifest.json", self.root))
        ok, message = apply_rollback(self.root, self.rb, self.skip)
        self.assertTrue(ok, message)
        self.assertEqual((self.root / "TwitchDropsSentinel.exe").read_bytes(), b"old")

    def test_the_check_is_case_insensitive(self):
        self.rb.mkdir(parents=True)
        (self.rb / "manifest.json").write_text(json.dumps({"from_version": "4.4.0", "to_version": "4.5.0", "created": 1.0,
                                                           "saved": ["twitchdropssentinel.EXE"], "added": []}), encoding="utf-8")
        self.touch("HellHarvest.exe")
        self.assertIsNone(rollback_info(self.rb / "manifest.json", self.root))


class FakeWinreg:
    """Just enough of winreg: one dict per key path, values by name."""
    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE, KEY_QUERY_VALUE, KEY_READ = 2, 1, 1
    REG_SZ = 1

    def __init__(self, run=None, approved=None):
        self.keys = {ss.RUN_KEY: dict(run or {}), ss.STARTUP_APPROVED_KEY: dict(approved or {})}

    def OpenKey(self, root, path, reserved=0, access=0):
        data = self.keys[path]

        class Key:
            def __enter__(self):
                return data

            def __exit__(self, *exc):
                return False
        return Key()

    def QueryValueEx(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        return key[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        key[name] = value

    def DeleteValue(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        del key[name]


class Autostart(TempDir):
    def setUp(self):
        super().setUp()
        self.mine = self.root / "App"
        self.mine.mkdir()
        self.command = f'"{self.mine}\\HellHarvest.exe" --minimized'

    def test_enable_writes_the_new_value_and_moves_a_legacy_one_of_this_folder(self):
        reg = FakeWinreg(run={"TwitchDropsSentinel": f'"{self.mine}\\TwitchDropsSentinel.exe" --minimized'},
                         approved={"TwitchDropsSentinel": b"\x02", "Other": b"\x02"})
        ss.apply_autostart(reg, True, self.command, self.mine)
        self.assertEqual(reg.keys[ss.RUN_KEY], {"HellHarvest": self.command})
        self.assertEqual(reg.keys[ss.STARTUP_APPROVED_KEY], {"Other": b"\x02"})

    def test_enable_leaves_the_legacy_value_of_another_copy(self):
        other = r'"C:\Elsewhere\Old\TwitchDropsSentinel.exe" --minimized'
        reg = FakeWinreg(run={"TwitchDropsSentinel": other})
        ss.apply_autostart(reg, True, self.command, self.mine)
        self.assertEqual(reg.keys[ss.RUN_KEY], {"HellHarvest": self.command, "TwitchDropsSentinel": other})

    def test_enable_does_not_mistake_a_sibling_folder_prefix_for_this_folder(self):
        sibling = f'"{self.mine}2\\TwitchDropsSentinel.exe" --minimized'
        reg = FakeWinreg(run={"TwitchDropsSentinel": sibling})
        ss.apply_autostart(reg, True, self.command, self.mine)
        self.assertIn("TwitchDropsSentinel", reg.keys[ss.RUN_KEY])

    def test_enable_in_a_legacy_folder_writes_the_legacy_value_only(self):
        (self.mine / "unins000.exe").write_bytes(b"x")
        command = f'"{self.mine}\\TwitchDropsSentinel.exe" --minimized'
        reg = FakeWinreg()
        ss.apply_autostart(reg, True, command, self.mine)
        self.assertEqual(reg.keys[ss.RUN_KEY], {"TwitchDropsSentinel": command})

    def test_disable_deletes_both_values_and_their_states_and_missing_is_fine(self):
        legacy = f'"{self.mine}\TwitchDropsSentinel.exe" --minimized'
        reg = FakeWinreg(run={"HellHarvest": "a", "TwitchDropsSentinel": legacy, "Keep": "c"}, approved={"HellHarvest": b"x"})
        ss.apply_autostart(reg, False, self.command, self.mine)
        self.assertEqual(reg.keys[ss.RUN_KEY], {"Keep": "c"})
        self.assertEqual(reg.keys[ss.STARTUP_APPROVED_KEY], {})
        ss.apply_autostart(reg, False, self.command, self.mine)  # nothing left: no error

    def test_disable_leaves_the_other_name_of_another_copy(self):
        other = r'"C:\Elsewhere\Old\TwitchDropsSentinel.exe" --minimized'
        reg = FakeWinreg(run={"HellHarvest": self.command, "TwitchDropsSentinel": other})
        ss.apply_autostart(reg, False, self.command, self.mine)
        self.assertEqual(reg.keys[ss.RUN_KEY], {"TwitchDropsSentinel": other})

    def test_status_reads_the_new_value_then_the_legacy_one(self):
        for run, expected in (({"HellHarvest": "new", "TwitchDropsSentinel": "old"}, (True, "new")),
                              ({"TwitchDropsSentinel": "old"}, (True, "old")), ({}, (False, ""))):
            reg = FakeWinreg(run=run)
            with mock.patch.object(ss.sys, "platform", "win32"), mock.patch.dict("sys.modules", {"winreg": reg}):
                self.assertEqual(ss.get_autostart_status(), expected, run)


class TaskNames(TempDir):
    def test_name_forms_share_one_digest(self):
        folder = Path(r"C:\Apps\Hell Harvest")
        new, legacy = gc.install_task_name(folder), gc.legacy_install_task_name(folder)
        digest = new.split("-", 1)[1]
        self.assertEqual(new, f"HellHarvestGiveaways-{digest}")
        self.assertEqual(legacy, f"FreeGamesClaimerStudio-{digest}")
        self.assertEqual(gc.install_task_name(Path(r"c:\apps\HELL HARVEST")), new)
        self.assertEqual(gc.LEGACY_TASK_NAME, "FreeGamesClaimerStudio")

    def test_a_legacy_folder_keeps_the_old_hashed_name(self):
        (self.root / "unins000.exe").write_bytes(b"x")
        self.assertEqual(gc.install_task_name(self.root), gc.legacy_install_task_name(self.root))
        (self.root / "uninstall-ids.txt").write_text("1", encoding="utf-8")
        self.assertTrue(gc.install_task_name(self.root).startswith("HellHarvestGiveaways-"))


class LegacyTaskAdoption(TempDir):
    def run_repair(self, existing):
        """existing: task name -> action dict. Returns the scheduler write scripts."""
        orch = gc.GiveawaysOrchestrator()
        writes = []

        async def query(force=False, task_name=gc.TASK_NAME):
            action = existing.get(task_name)
            return {"exists": action is not None, "action": action or {}}

        async def write(script):
            writes.append(script)

        with mock.patch.object(orch, "_query_scheduler", query), mock.patch.object(orch, "_run_scheduler_write", write):
            asyncio.run(orch.repair_task_paths())
        return writes

    @staticmethod
    def runner_action(runner):
        return {"execute": "conhost.exe", "arguments": f'node.exe "{runner}"'}

    def test_hashed_legacy_name_is_adopted_first_then_the_shared_one_is_dropped(self):
        here = str(gc.resolve_fgc_root() / "runner.js")
        hashed, bare = gc.legacy_install_task_name(gc.PROJECT_DIR), gc.LEGACY_TASK_NAME
        with mock.patch.object(gc, "TASK_NAME", "HellHarvestGiveaways-test"), \
                mock.patch.object(gc, "LEGACY_TASK_NAMES", (hashed, bare)):
            writes = self.run_repair({hashed: self.runner_action(here), bare: self.runner_action(here)})
        self.assertEqual(len(writes), 2, writes)
        self.assertIn(f"Get-ScheduledTask -TaskName '{hashed}'", writes[0])
        self.assertIn("-InputObject $t", writes[0])
        self.assertIn(f"Unregister-ScheduledTask -TaskName '{hashed}'", writes[0])
        self.assertIn(f"Unregister-ScheduledTask -TaskName '{bare}'", writes[1])
        self.assertIn("-ErrorAction SilentlyContinue", writes[1], "the script registers only when the new task is missing")

    def test_only_the_bare_3_7_0_task_is_adopted_under_the_new_name(self):
        here = str(gc.resolve_fgc_root() / "runner.js")
        hashed, bare = gc.legacy_install_task_name(gc.PROJECT_DIR), gc.LEGACY_TASK_NAME
        with mock.patch.object(gc, "LEGACY_TASK_NAMES", (hashed, bare)):
            writes = self.run_repair({bare: self.runner_action(here)})
        self.assertEqual(len(writes), 1)
        self.assertIn(f"Register-ScheduledTask -TaskName '{gc.TASK_NAME}' -InputObject $t", writes[0])

    def test_a_legacy_task_of_another_install_is_left_alone(self):
        runner = self.root / "other" / "runner.js"
        runner.parent.mkdir()
        runner.write_text("//", encoding="utf-8")
        hashed, bare = gc.legacy_install_task_name(gc.PROJECT_DIR), gc.LEGACY_TASK_NAME
        with mock.patch.object(gc, "LEGACY_TASK_NAMES", (hashed, bare)):
            self.assertEqual(self.run_repair({hashed: self.runner_action(str(runner)), bare: self.runner_action(str(runner))}), [])


if __name__ == "__main__":
    unittest.main()
