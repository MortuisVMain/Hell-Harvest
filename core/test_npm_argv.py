"""The runtime engine install uses the lockfile (npm ci) and runs no install scripts; npm install only without a lockfile."""
import giveaways_controller as g


def test_lockfile_present_uses_ci_without_scripts(tmp_path):
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    assert g.npm_install_argv(tmp_path) == ["cmd.exe", "/c", "npm", "ci", "--no-audit", "--no-fund", "--ignore-scripts"]


def test_no_lockfile_falls_back_to_install(tmp_path):
    argv = g.npm_install_argv(tmp_path)
    assert argv[:4] == ["cmd.exe", "/c", "npm", "install"]
    assert "ci" not in argv
