class TestRemoveDir:
    """Intent: a temporary folder that cannot be removed is reported in the debug log."""

    def test_failure_is_logged_not_raised(self, util_module, tmp_path, monkeypatch, capsys):
        folder = tmp_path / 'work'
        folder.mkdir()

        def broken(path):
            raise PermissionError('in use')
        monkeypatch.setattr(util_module.shutil, 'rmtree', broken)

        util_module.remove_dir(str(folder))

        assert 'could not remove temporary folder' in capsys.readouterr().err

    def test_none_and_missing_folders_are_ignored(self, util_module, tmp_path, capsys):
        util_module.remove_dir(None)
        util_module.remove_dir(str(tmp_path / 'absent'))

        assert capsys.readouterr().err == ''
