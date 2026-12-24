import json



def read_json(path):
    return json.loads(path.read_text())


def folder(add_metadata, uuid, name, parent='', **extra):
    add_metadata(uuid, type='CollectionType', visibleName=name, parent=parent, **extra)


class Completed:
    def __init__(self, returncode=0, stdout=''):
        self.returncode, self.stdout = returncode, stdout


class FakeProcesses:
    """Records subprocess.run calls; the app counts as running for *running_polls* checks."""

    def __init__(self, running_polls):
        self.running_polls = running_polls
        self.commands = []

    def run(self, command, **kwargs):
        self.commands.append(command)
        if command[0] == 'pgrep':
            if self.running_polls > 0 and command[-1] == 'reMarkable':
                self.running_polls -= 1
                return Completed(0)
            return Completed(1)
        return Completed(0)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class TestStoppingTheApp:
    """Intent: exact-name matching, a polite quit on macOS, polling up to ~15 s."""

    def use(self, app_module, monkeypatch, platform, running_polls):
        processes = FakeProcesses(running_polls)
        monkeypatch.setattr(app_module, '_platform', lambda: platform)
        monkeypatch.setattr(app_module.subprocess, 'run', processes.run)
        return processes

    def test_running_check_matches_exact_names_only(self, app_module, monkeypatch):
        processes = self.use(app_module, monkeypatch, 'mac', 0)

        assert app_module.is_remarkable_app_running() is False
        assert processes.commands == [['pgrep', '-x', 'reMarkable'], ['pgrep', '-x', 'remarkable']]

    def test_mac_asks_the_app_to_quit_and_waits_until_it_exits(self, app_module, monkeypatch):
        processes = self.use(app_module, monkeypatch, 'mac', 3)
        clock = FakeClock()

        stopped = app_module.stop_remarkable_app(sleep=clock.sleep, clock=clock)

        assert stopped is True
        assert processes.commands[0] == ['osascript', '-e', 'quit app "reMarkable"']
        assert not any(c[0] == 'pkill' for c in processes.commands)
        assert 0 < clock.now < 15

    def test_an_app_that_never_exits_is_reported_after_about_15_seconds(self, app_module, monkeypatch, logged):
        self.use(app_module, monkeypatch, 'mac', 10 ** 6)
        clock = FakeClock()

        stopped = app_module.stop_remarkable_app(sleep=clock.sleep, clock=clock)

        assert stopped is False
        assert 15 <= clock.now < 16
        assert 'still running' in logged()

    def test_linux_kills_by_exact_process_name(self, app_module, monkeypatch):
        processes = self.use(app_module, monkeypatch, 'linux', 0)

        assert app_module.stop_remarkable_app(sleep=lambda s: None) is True
        assert ['pkill', '-x', 'reMarkable'] in processes.commands
        assert not any('-f' in c for c in processes.commands)

    def test_windows_closes_reMarkable_exe_by_image_name(self, app_module, monkeypatch):
        commands = []

        def run(command, **kwargs):
            commands.append(command)
            return Completed(0, stdout='' if command[0] == 'tasklist' else 'x')

        monkeypatch.setattr(app_module, '_platform', lambda: 'windows')
        monkeypatch.setattr(app_module.subprocess, 'run', run)

        assert app_module.stop_remarkable_app(sleep=lambda s: None) is True
        assert commands[0] == ['taskkill', '/F', '/IM', 'reMarkable.exe']

    def test_failure_to_run_the_quit_command_is_a_failed_stop(self, app_module, monkeypatch, logged):
        monkeypatch.setattr(app_module, '_platform', lambda: 'mac')

        def run(command, **kwargs):
            raise FileNotFoundError('osascript')
        monkeypatch.setattr(app_module.subprocess, 'run', run)

        assert app_module.stop_remarkable_app(sleep=lambda s: None) is False
        assert logged()


class TestWindowsExecutable:
    """Intent: start reMarkable.exe from its install folder, never from %APPDATA%."""

    ENV = {'ProgramFiles': r'C:\Program Files', 'ProgramFiles(x86)': r'C:\Program Files (x86)',
           'APPDATA': r'C:\Users\me\AppData\Roaming'}

    def test_install_folders_come_first_then_registry(self, app_module):
        candidates = app_module.windows_executable_candidates(
            self.ENV, registry_path=r'D:\Apps\reMarkable\reMarkable.exe')

        assert candidates == [
            r'C:\Program Files\reMarkable\reMarkable.exe',
            r'C:\Program Files (x86)\reMarkable\reMarkable.exe',
            r'D:\Apps\reMarkable\reMarkable.exe']

    def test_the_data_folder_is_never_a_candidate(self, app_module):
        candidates = app_module.windows_executable_candidates(self.ENV)

        assert candidates == [
            r'C:\Program Files\reMarkable\reMarkable.exe',
            r'C:\Program Files (x86)\reMarkable\reMarkable.exe']

    def start(self, app_module, monkeypatch, existing):
        launched = []
        monkeypatch.setattr(app_module, '_platform', lambda: 'windows')
        monkeypatch.setattr(app_module, 'windows_executable_candidates',
                            lambda **kw: [
                                r'C:\Program Files\reMarkable\reMarkable.exe',
                                r'C:\Program Files (x86)\reMarkable\reMarkable.exe'])
        monkeypatch.setattr(app_module.os.path, 'exists', lambda p: p in existing)
        monkeypatch.setattr(app_module.subprocess, 'Popen',
                            lambda command, **kw: launched.append(command))
        return launched

    def test_the_first_existing_candidate_is_launched(self, app_module, monkeypatch):
        launched = self.start(app_module, monkeypatch,
                              {r'C:\Program Files (x86)\reMarkable\reMarkable.exe'})

        assert app_module.start_remarkable_app() is True
        assert launched == [[r'C:\Program Files (x86)\reMarkable\reMarkable.exe']]

    def test_nothing_installed_returns_false_and_logs_where_it_looked(self, app_module, monkeypatch, logged):
        launched = self.start(app_module, monkeypatch, set())

        assert app_module.start_remarkable_app() is False
        assert launched == []
        assert 'Program Files' in logged()


class TestStartingTheAppOnMac:
    def test_returns_false_when_open_fails(self, app_module, monkeypatch):
        monkeypatch.setattr(app_module, '_platform', lambda: 'mac')
        monkeypatch.setattr(app_module.subprocess, 'run',
                            lambda command, **kw: Completed(1))

        assert app_module.start_remarkable_app() is False


class TestMacCommandErrorsAreLogged:
    """Intent: a refused quit or a failed relaunch on macOS leaves a debug-log message."""

    def test_osascript_failure_is_logged_with_its_error(self, app_module, monkeypatch, logged):
        class Result:
            returncode = 1
            stdout = ''
            stderr = 'Not authorized to send Apple events (-1743)'

        monkeypatch.setattr(app_module, '_platform', lambda: 'mac')
        monkeypatch.setattr(app_module.subprocess, 'run', lambda command, **kw: (
            Result() if command[0] == 'osascript' else Completed(1)))

        app_module.stop_remarkable_app(timeout=0, sleep=lambda s: None)

        text = logged()
        assert 'osascript' in text and '-1743' in text

    def test_open_failure_is_logged_with_its_error(self, app_module, monkeypatch, logged):
        class Result:
            returncode = 1
            stderr = 'Unable to find application named reMarkable'

        monkeypatch.setattr(app_module, '_platform', lambda: 'mac')
        monkeypatch.setattr(app_module.subprocess, 'run', lambda command, **kw: Result())

        assert app_module.start_remarkable_app() is False
        text = logged()
        assert 'open -a' in text and 'Unable to find' in text
