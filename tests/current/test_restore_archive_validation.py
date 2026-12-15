from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_restore_uses_shared_windows_archive_path_validator():
    restore = (ROOT / "ops" / "restore_dataforge.ps1").read_text(encoding="utf-8")
    helper = (ROOT / "ops" / "restore_archive_validation.ps1").read_text(encoding="utf-8")
    assert 'restore_archive_validation.ps1' in restore
    assert 'Get-DataForgeValidatedArchiveEntries' in restore
    assert '.Replace([char]92, [char]47)' in helper
    assert "backup-manifest.json" in helper


def test_restore_validates_snapshot_before_extraction():
    restore = (ROOT / "ops" / "restore_dataforge.ps1").read_text(encoding="utf-8")
    assert 'Copy-Item -LiteralPath $ArchivePath -Destination $archiveSnapshot' in restore
    assert 'OpenRead($archiveSnapshot)' in restore
    assert 'Expand-Archive -LiteralPath $archiveSnapshot' in restore
    assert restore.index('Get-DataForgeValidatedArchiveEntries') < restore.index('Expand-Archive -LiteralPath $archiveSnapshot')


def test_restore_path_validator_rejects_windows_escape_and_special_paths():
    helper = (ROOT / "ops" / "restore_archive_validation.ps1").read_text(encoding="utf-8")
    assert "StartsWith('/')" in helper
    assert "Contains(':')" in helper
    assert "-eq '..'" in helper
    assert "OrdinalIgnoreCase" in helper
    assert "symbolic-link" in helper
