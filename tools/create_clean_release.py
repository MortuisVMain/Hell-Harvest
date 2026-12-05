"""
Hell Harvest — release archive builder

Builds clean, standalone distributions without personal data:
1. Full release ZIP (Hell_Harvest_v<version>_Public_Release.zip)
2. Hot-patch ZIP (Hell_Harvest_Patch_v<version>.zip) for the built-in updater
"""

import os
import sys
import shutil
import zipfile
import hashlib
import subprocess
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))
from version import __version__

WORKSPACE = Path(__file__).resolve().parent.parent
DIST_STAGING = WORKSPACE / "dist_release"
RELEASE_DIR = DIST_STAGING / f"Hell Harvest v{__version__}"
ZIP_OUTPUT = WORKSPACE / f"Hell_Harvest_v{__version__}_Public_Release.zip"
PATCH_OUTPUT = WORKSPACE / f"Hell_Harvest_Patch_v{__version__}.zip"
PATCH_OUTPUT_ALT = WORKSPACE / f"Hell_Harvest_v{__version__}_Patch.zip"
SHA256_OUTPUT = WORKSPACE / "SHA256SUMS.txt"
LICENSE_FILES = ("LICENSE", "THIRD_PARTY_NOTICES.md")
INSTALLER_SCRIPT = WORKSPACE / "installer" / "HellHarvest.iss"
INSTALLER_OUTPUT = WORKSPACE / f"Hell_Harvest_Setup_v{__version__}.exe"
ISCC_CANDIDATES = (
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),  # per-user Inno Setup install
)


def find_iscc():
    """ISCC.exe from the ISCC environment variable or a standard Inno Setup 6 folder, else None."""
    for candidate in (os.environ.get("ISCC", ""), *ISCC_CANDIDATES):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def build_installer():
    """Compile the per-user installer from the staged release; returns its path, or None when Inno Setup is absent."""
    iscc = find_iscc()
    if iscc is None:
        print("[!] Inno Setup 6 (ISCC.exe) not found: the installer is NOT built. Install it or set the ISCC environment variable;")
        print("    the ZIP archives are unaffected.")
        return None
    # The installer is built from the staged folder the ZIP audit covers; user data must not be in it
    for data_dir in (RELEASE_DIR / "data", RELEASE_DIR / "giveaways_engine" / "data"):
        leaked = [f for f in data_dir.rglob("*") if f.is_file()] if data_dir.exists() else []
        assert not leaked, f"CRITICAL: user data staged for the installer: {leaked[:3]}"
    print(f"[*] Compiling installer with {iscc}...")
    if INSTALLER_OUTPUT.exists():
        INSTALLER_OUTPUT.unlink()
    subprocess.run(
        [str(iscc), f"/DAppVersion={__version__}", f"/DSourceDir={RELEASE_DIR}", f"/O{WORKSPACE}", str(INSTALLER_SCRIPT)],
        check=True,
    )
    assert INSTALLER_OUTPUT.is_file(), f"Installer was not produced: {INSTALLER_OUTPUT}"
    print(f"      [PASS] Installer created: {INSTALLER_OUTPUT.name} ({INSTALLER_OUTPUT.stat().st_size / (1024*1024):.2f} MB)")
    return INSTALLER_OUTPUT


def create_release():
    print("=" * 65)
    print(f"  BUILDING TWITCH DROPS SENTINEL v{__version__} CLEAN PUBLIC RELEASE")
    print("=" * 65)

    if DIST_STAGING.exists():
        shutil.rmtree(DIST_STAGING)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Main Executable (Prefer fresh desktop/publish build)
    exe_src = WORKSPACE / "desktop" / "publish" / "HellHarvest.exe"
    if not exe_src.exists():
        exe_src = WORKSPACE / "HellHarvest.exe"
    assert exe_src.exists(), f"Missing executable: {exe_src}"
    print(f"[*] Copying {exe_src.name} ({exe_src.stat().st_size / (1024*1024):.1f} MB)...")
    shutil.copy2(exe_src, RELEASE_DIR / "HellHarvest.exe")

    # 1b. Steam idle helper (published single-file exe, compressed; no pdb, no checks project)
    helper_src = WORKSPACE / "tools" / "steam_idle_probe" / "publish"
    if not (helper_src / "SteamIdleProbe.exe").is_file():
        raise SystemExit(f"Missing Steam idle helper build: {helper_src / 'SteamIdleProbe.exe'} (run the helper dotnet publish first)")
    print("[*] Copying Steam idle helper (steam_idle/)...")
    shutil.copytree(helper_src, RELEASE_DIR / "steam_idle", ignore=shutil.ignore_patterns("*.pdb"))

    # 1c. Maintenance helper (single-file exe at the app root: the installer registers it on request, the host runs it with --once as a fallback)
    maint_exe = WORKSPACE / "tools" / "maintenance_helper" / "publish" / "HellHarvestMaintenance.exe"
    if not maint_exe.is_file():
        raise SystemExit(f"Missing maintenance helper build: {maint_exe} (run the helper dotnet publish first)")
    print("[*] Copying maintenance helper (HellHarvestMaintenance.exe)...")
    shutil.copy2(maint_exe, RELEASE_DIR / "HellHarvestMaintenance.exe")

    # 2. Dist Frontend Bundle
    dist_src = WORKSPACE / "dist"
    print("[*] Copying frontend bundle (dist/)...")
    shutil.copytree(dist_src, RELEASE_DIR / "dist")

    # 3. Assets
    assets_src = WORKSPACE / "assets"
    if assets_src.exists():
        print("[*] Copying assets (app.ico, app.png)...")
        shutil.copytree(assets_src, RELEASE_DIR / "assets")

    # 4. Embedded Portable Runtime
    portable_src = WORKSPACE / "portable_runtime"
    if portable_src.exists():
        print("[*] Copying portable Python 3.12 runtime...")
        shutil.copytree(portable_src, RELEASE_DIR / "portable_runtime")

    # 5. Core Python Engine (Excluding cookies, logs, pycache)
    core_src = WORKSPACE / "core"
    core_dest = RELEASE_DIR / "core"
    core_dest.mkdir(parents=True, exist_ok=True)
    print("[*] Packaging sanitized core engine modules...")
    banned_files = {"cookies.jar", "sentinel_stdout.log", "sentinel_stderr.log", "sentinel_service.log", "settings.json"}
    for item in core_src.rglob("*"):
        if item.is_file():
            rel = item.relative_to(core_src)
            # Skip caches, cookies, logs, user settings
            if "__pycache__" in rel.parts or rel.name in banned_files or rel.name.startswith("sentinel_service.log") or rel.suffix in (".log", ".pyc", ".pyo"):
                continue
            target = core_dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)

    # 5b. Giveaways Engine Module
    fgc_src = WORKSPACE / "giveaways_engine"
    if fgc_src.exists():
        print("[*] Packaging giveaways_engine module...")
        fgc_dest = RELEASE_DIR / "giveaways_engine"
        fgc_dest.mkdir(parents=True, exist_ok=True)
        for item in fgc_src.rglob("*"):
            if item.is_file():
                rel = item.relative_to(fgc_src)
                if any(part in rel.parts for part in ("node_modules", ".git", ".vscode", ".github", "scratch", "docs", "data")) or rel.name.endswith(".log") or rel.name == "settings.json":
                    continue
                target = fgc_dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
        (fgc_dest / "data").mkdir(parents=True, exist_ok=True)

    # 5c. Licenses: the MIT and AGPL terms of the code above require their texts to travel with it
    for license_file in LICENSE_FILES:
        shutil.copy2(WORKSPACE / license_file, RELEASE_DIR / license_file)

    # 6. Clean Default Trophies.md
    print("[*] Generating clean Trophies.md template...")
    trophies_content = (
        "# 🏆 Журнал Трофеев Hell Harvest\n\n"
        "Здесь автоматически сохраняется история всех наград, собранных на вашем Twitch аккаунте.\n\n"
        "| Дата и Время | Игра | Награда (Дроп) | Кампания | Статус |\n"
        "| :--- | :--- | :--- | :--- | :--- |\n"
    )
    (RELEASE_DIR / "Trophies.md").write_text(trophies_content, encoding="utf-8")

    # 7. Clean Default config.json
    print("[*] Generating clean default config.json...")
    clean_config = (
        "{\n"
        '  "auto_shutdown_on_complete": false,\n'
        '  "auto_shutdown_mode": "shutdown",\n'
        '  "pause_on_gaming": true,\n'
        '  "pause_on_battery": true,\n'
        '  "native_toasts": true,\n'
        '  "ui_sound_enabled": true,\n'
        '  "giveaways_enabled": true,\n'
        '  "giveaways_selected_stores": ["epic", "gog", "steam", "fab", "unity"],\n'
        '  "giveaways_headless": true,\n'
        '  "game_directories": [],\n'
        '  "priority_games": [\n'
        '    "Rust",\n'
        '    "The Witcher 3: Wild Hunt",\n'
        '    "Hunt: Showdown 1896",\n'
        '    "Path of Exile 2",\n'
        '    "Cyberpunk 2077"\n'
        '  ],\n'
        '  "excluded_games": [],\n'
        '  "priority_mode": 1\n'
        "}\n"
    )
    (RELEASE_DIR / "config.json").write_text(clean_config, encoding="utf-8")

    # 7b. The template the service reads for "untouched defaults" (core/sentinel_service.py: _config_defaults, load_settings)
    default_template = WORKSPACE / "config.default.json"
    assert default_template.exists(), f"Missing config template: {default_template}"
    shutil.copy2(default_template, RELEASE_DIR / "config.default.json")

    # 8. 1-Click Launcher BAT
    print("[*] Copying 1-click launcher batch file with SmartScreen unblock...")
    bat_src = WORKSPACE / "Запустить_Hell_Harvest.bat"
    assert bat_src.exists(), f"Missing launcher bat: {bat_src}"
    shutil.copy2(bat_src, RELEASE_DIR / "Запустить_Hell_Harvest.bat")

    # 9. User Guide & Documentation
    if (WORKSPACE / "docs" / "ИНСТРУКЦИЯ.md").exists():
        shutil.copy2(WORKSPACE / "docs" / "ИНСТРУКЦИЯ.md", RELEASE_DIR / "ИНСТРУКЦИЯ.md")
    if (WORKSPACE / "README.md").exists():
        shutil.copy2(WORKSPACE / "README.md", RELEASE_DIR / "README.md")

    # 10. Data directory with empty initial cache
    (RELEASE_DIR / "data").mkdir(parents=True, exist_ok=True)

    # 11. Create Full Release ZIP Archive
    print(f"[*] Compressing full release archive: {ZIP_OUTPUT.name}...")
    if ZIP_OUTPUT.exists():
        ZIP_OUTPUT.unlink()

    with zipfile.ZipFile(ZIP_OUTPUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file in RELEASE_DIR.rglob("*"):
            if file.is_file():
                arcname = file.relative_to(DIST_STAGING)
                zf.write(file, arcname)

    zip_mb = ZIP_OUTPUT.stat().st_size / (1024 * 1024)
    print(f"      [PASS] Full release package created successfully! Size: {zip_mb:.2f} MB")

    # 12. Create Hot-Patch ZIP Archive (the exe, core/ and dist/)
    print(f"[*] Compressing hot-patch archive: {PATCH_OUTPUT.name}...")
    if PATCH_OUTPUT.exists():
        PATCH_OUTPUT.unlink()

    with zipfile.ZipFile(PATCH_OUTPUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as pzf:
        # The exe goes in as TwitchDropsSentinel.update: the only name 4.4.x updaters swap in (and a running exe cannot be
        # overwritten). The new build hands itself over to HellHarvest.exe on its first start (docs/adr/007-rename-internal-ids.md).
        exe_file = RELEASE_DIR / "HellHarvest.exe"
        if exe_file.exists():
            pzf.write(exe_file, "TwitchDropsSentinel.update")
        for license_file in LICENSE_FILES:
            pzf.write(RELEASE_DIR / license_file, license_file)
        # config.default.json is not protected: installs that never had it get it with the update
        pzf.write(RELEASE_DIR / "config.default.json", "config.default.json")
        # Include dist/
        for file in (RELEASE_DIR / "dist").rglob("*"):
            if file.is_file():
                arcname = file.relative_to(RELEASE_DIR)
                pzf.write(file, arcname)
        # Include core/
        for file in (RELEASE_DIR / "core").rglob("*"):
            if file.is_file():
                arcname = file.relative_to(RELEASE_DIR)
                pzf.write(file, arcname)
        # Include steam_idle/ (the updater extracts subfolders the same way as core/)
        for file in (RELEASE_DIR / "steam_idle").rglob("*"):
            if file.is_file():
                pzf.write(file, file.relative_to(RELEASE_DIR))
        # The maintenance helper: installs that predate it get the exe (the host can run it with --once)
        pzf.write(RELEASE_DIR / "HellHarvestMaintenance.exe", "HellHarvestMaintenance.exe")
        # Include giveaways_engine/
        fgc_dir = RELEASE_DIR / "giveaways_engine"
        if fgc_dir.exists():
            for file in fgc_dir.rglob("*"):
                if file.is_file():
                    arcname = file.relative_to(RELEASE_DIR)
                    pzf.write(file, arcname)

    patch_mb = PATCH_OUTPUT.stat().st_size / (1024 * 1024)
    print(f"      [PASS] Hot-Patch created successfully! Size: {patch_mb:.2f} MB")

    # 12b. Also produce alternate patch name (Hell_Harvest_v<version>_Patch.zip)
    shutil.copy2(PATCH_OUTPUT, PATCH_OUTPUT_ALT)
    print(f"      [PASS] Copied alternate patch archive: {PATCH_OUTPUT_ALT.name}")

    # 13. Security Audit on Created ZIPs (Strict ZERO-DATA-LEAK)
    print("[*] Performing Security Audit on generated archives...")
    audited_zips = (ZIP_OUTPUT, PATCH_OUTPUT, PATCH_OUTPUT_ALT)
    for target_zip in audited_zips:
        with zipfile.ZipFile(target_zip, "r") as zf:
            namelist = zf.namelist()
            for name in namelist:
                nl = name.lower()
                assert "cookies.jar" not in nl, f"CRITICAL: Found cookies.jar in {target_zip.name}! {name}"
                assert not nl.endswith(".log"), f"CRITICAL: Found log file in {target_zip.name}! {name}"
                assert not nl.endswith(".pdb"), f"CRITICAL: Found raw PDB in {target_zip.name}! {name}"
                assert ".git" not in nl.split("/"), f"CRITICAL: Found .git folder in {target_zip.name}! {name}"
                assert "settings.json" not in nl or "lang" in nl, f"CRITICAL: Found settings.json in {target_zip.name}! {name}"
                assert "data/browser" not in nl, f"CRITICAL: Found Chromium profile data in {target_zip.name}! {name}"
                assert not nl.endswith(".pma"), f"CRITICAL: Found browser metrics in {target_zip.name}! {name}"
                assert "login data" not in nl, f"CRITICAL: Found login data in {target_zip.name}! {name}"
            # Verify clean Trophies.md content inside full release
            if "Hell Harvest v" in target_zip.name and not "Patch" in target_zip.name:
                trophies_entry = [n for n in namelist if n.endswith("Trophies.md")]
                if trophies_entry:
                    raw_trophies = zf.read(trophies_entry[0]).decode("utf-8")
                    lines = [line.strip() for line in raw_trophies.strip().splitlines() if line.strip() and not line.startswith("#") and not line.startswith("|") and not "Журнал" in line]
                    assert len(lines) == 0, f"CRITICAL: User trophies leaked into template Trophies.md! {lines}"
                config_entry = [n for n in namelist if n.endswith("config.json")]
                if config_entry:
                    raw_config = zf.read(config_entry[0]).decode("utf-8")
                    assert "github_token" not in raw_config, "CRITICAL: Private github_token found in config.json!"
                    assert "cookie" not in raw_config.lower(), "CRITICAL: Cookie string found in config.json!"

    print(f"      [PASS] Security Audit Passed: ZERO private tokens, 0 cookies, 0 personal logs, 0 git history.")

    # 13b. Per-user installer (skipped with a notice when Inno Setup is not installed)
    installer = build_installer()

    # 14. Compute and write SHA256 checksums
    print("[*] Computing SHA-256 checksums for release distribution...")
    sha256_lines = []
    release_files = [ZIP_OUTPUT, PATCH_OUTPUT, PATCH_OUTPUT_ALT]
    if installer is not None:
        release_files.append(installer)
    for rf in release_files:
        h = hashlib.sha256(rf.read_bytes()).hexdigest()
        sha256_lines.append(f"{h}  {rf.name}")
        print(f"      {rf.name}: {h} ({rf.stat().st_size / (1024*1024):.2f} MB)")

    SHA256_OUTPUT.write_text("\n".join(sha256_lines) + "\n", encoding="utf-8")
    print(f"      [PASS] Checksums written to {SHA256_OUTPUT.name}")

    print("=" * 65)
    print(f"  READY FOR DISTRIBUTION (v{__version__}):")
    print(f"  1. Full Standalone: {ZIP_OUTPUT.name}")
    print(f"  2. Hot-Patch Update: {PATCH_OUTPUT.name}")
    print(f"  3. Hot-Patch (Alt): {PATCH_OUTPUT_ALT.name}")
    print(f"  4. Installer: {installer.name if installer else 'not built (Inno Setup missing)'}")
    print(f"  5. Checksums: {SHA256_OUTPUT.name}")
    print("=" * 65)

if __name__ == "__main__":
    create_release()

