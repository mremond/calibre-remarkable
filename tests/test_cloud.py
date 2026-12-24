"""Tests for cloud.py: the rmapi wrapper.

Outputs are copied from real rmapi v0.0.35 runs against rmfakecloud
(tests/fixtures/rmapi). A stand-in rmapi program (fake_rmapi.py) replays them,
so each test sees the real command lines the plugin runs.
Intent for every test: the approved plan for the cloud destination
(pairing by stdin, nested folders, id from stat, replace keeping annotations,
never --force or rm, one clear message per failure).
"""
import json
from datetime import datetime, timezone
import os
import sys

import pytest

from conftest import make_pdf
from fake_rmapi import FakeRmapi, fixture, rule

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='the stand-in rmapi is a script')

NAME = 'Wells-1 La Machine à explorer le temps - H. G. Wells'
DOCUMENT_ID = '27bbe29f-59c7-4122-94bd-605ddde9e639'  # ID in fixtures/rmapi/stat.json


def make_client(cloud_module, tmp_path, rules, **kwargs):
    fake = FakeRmapi(tmp_path, rules)
    config = tmp_path / 'config' / 'rmapi.conf'
    return fake, cloud_module.Rmapi(fake.program, str(config), **kwargs)


class TestParseFolders:
    """Intent: the folder picker reads `rmapi -json find /`."""

    def test_real_find_output_gives_folders_by_path_without_trash(self, cloud_module):
        folders = cloud_module.parse_folders(fixture('find.json'))

        assert [f['path'] for f in folders] == ['/Livres', '/Livres/Science-fiction', '/Mes Livres']
        assert folders[1]['uuid'] == '0c255b96-bf7a-41c9-b586-1d09ed3ed459'
        assert folders[1]['name'] == 'Science-fiction'

    def test_documents_are_not_folders(self, cloud_module):
        paths = [f['path'] for f in cloud_module.parse_folders(fixture('find.json'))]

        assert not any('Wells' in p for p in paths)

    @pytest.mark.parametrize('output', ['', 'not json', '{"id": "x"}', '[{"name": "no id"}, 3]'])
    def test_unreadable_output_is_a_clear_error(self, cloud_module, output):
        with pytest.raises(cloud_module.CloudError) as raised:
            cloud_module.parse_folders(output)

        assert raised.value.kind == 'failed'


class TestClassifyFailure:
    """Intent: every failure class has its own plain message, and none shows rmapi's output."""

    @pytest.mark.parametrize('name, kind', [
        ('put_duplicate.stderr', 'exists'),
        ('stat_missing.stderr', 'missing'),
        ('folder_missing.stderr', 'missing'),
        ('pair_wrong_code.txt', 'bad_code'),
        ('no_token.txt', 'unpaired'),
        ('network_unreachable.stderr', 'network'),
    ])
    def test_real_rmapi_output(self, cloud_module, name, kind):
        assert cloud_module.classify_failure(fixture(name), 1).kind == kind

    @pytest.mark.parametrize('text, kind', [
        # Texts from rmapi v0.0.35's source: transport.go builds both of them.
        ('ERROR: transport.go:1: request failed with status 429', 'rate_limited'),
        ('ERROR: api.go:1: 401 Unauthorized', 'unpaired'),
        ('ERROR: main.go:86: Error:  request failed with status 403', 'refused'),
        ('ERROR: main.go:86: Error:  request failed with status 502', 'refused'),
    ])
    def test_texts_from_rmapi_source(self, cloud_module, text, kind):
        assert cloud_module.classify_failure(text, 1).kind == kind

    @pytest.mark.parametrize('wrapper', [
        'ERROR: auth.go:92: failed to create a new device token',
        'ERROR: auth.go:53: failed to create user token from device token',
    ])
    @pytest.mark.parametrize('cause, kind', [
        ('Post "https://x/token": dial tcp 1.2.3.4:443: connect: connection refused', 'network'),
        ('request failed with status 429', 'rate_limited'),
        ('request failed with status 502', 'refused'),
    ])
    def test_a_cause_wrapped_by_a_pairing_text_is_reported_as_the_cause(
            self, cloud_module, wrapper, cause, kind):
        # rmapi v0.0.35 wraps the failure of a token step in the wrapper text.
        assert cloud_module.classify_failure(wrapper + ' ' + cause, 1).kind == kind

    def test_the_connect_page_is_the_one_rmapi_asks_for(self, cloud_module):
        assert cloud_module.CONNECT_URL in fixture('pair_wrong_code.txt')
        assert 'my.remarkable.com/device/browser/connect' in str(
            cloud_module.classify_failure(fixture('pair_wrong_code.txt'), 1))

    def test_each_message_is_distinct_and_the_429_one_names_the_status(self, cloud_module):
        texts = [fixture('put_duplicate.stderr'), fixture('pair_wrong_code.txt'),
                 fixture('no_token.txt'), fixture('network_unreachable.stderr'),
                 'request failed with status 429', 'request failed with status 403']
        messages = [str(cloud_module.classify_failure(t, 1)) for t in texts]

        assert len(set(messages)) == len(messages)
        assert 'HTTP 429' in messages[4]
        assert 'desktop app' in messages[5]

    def test_unknown_output_is_not_repeated(self, cloud_module):
        error = cloud_module.classify_failure('boom devicetoken: SECRET-VALUE', 3)

        assert error.kind == 'failed'
        assert 'SECRET-VALUE' not in str(error)
        assert '3' in str(error)


class TestResolveProgram:
    """Intent: the settings path wins; else the pinned download; else a message.
    An rmapi found on PATH is never used: only the pinned download or a path the person set."""

    @pytest.fixture
    def installed(self, tmp_path, monkeypatch):
        """An install folder whose pinned program digest is that of a file typed here."""
        import hashlib
        from conftest import plugin_module
        install = plugin_module('rmapi_install')
        content = b'#!/bin/sh\necho stand-in\n'
        digest = hashlib.sha256(content).hexdigest()
        pins = {'linux-amd64': ('a.tar.gz', 'x', 'rmapi', digest)}
        monkeypatch.setattr(install, 'PINS', pins)
        directory = tmp_path / 'cloud'
        program = directory / 'rmapi' / install.RMAPI_VERSION / 'rmapi'
        program.parent.mkdir(parents=True)
        program.write_bytes(content)
        return directory, program

    def test_the_settings_path_wins(self, cloud_module, installed, tmp_path):
        directory, _ = installed
        mine = tmp_path / 'my-rmapi'
        mine.write_text('x')

        assert cloud_module.resolve_program(str(mine), str(directory), key='linux-amd64') == (str(mine), 'setting')

    def test_a_wrong_settings_path_is_not_replaced_by_another_program(self, cloud_module, installed, tmp_path):
        directory, _ = installed

        with pytest.raises(cloud_module.CloudError) as raised:
            cloud_module.resolve_program(str(tmp_path / 'nope'), str(directory), key='linux-amd64')

        assert raised.value.kind == 'absent'

    def test_the_downloaded_program_with_the_pinned_digest_is_used(self, cloud_module, installed):
        directory, program = installed

        assert cloud_module.resolve_program('', str(directory), key='linux-amd64') == (str(program), 'installed')

    def test_a_downloaded_program_with_another_digest_is_refused(self, cloud_module, installed):
        directory, program = installed
        program.write_bytes(b'#!/bin/sh\necho tampered\n')

        with pytest.raises(cloud_module.CloudError) as raised:
            cloud_module.resolve_program('', str(directory), key='linux-amd64')

        assert raised.value.kind == 'digest'

    def test_an_rmapi_on_path_is_not_used(self, cloud_module, tmp_path, monkeypatch):
        bin_dir = tmp_path / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'rmapi').write_text('#!/bin/sh\n')
        os.chmod(bin_dir / 'rmapi', 0o755)
        monkeypatch.setenv('PATH', str(bin_dir))

        with pytest.raises(cloud_module.CloudError) as raised:
            cloud_module.resolve_program('', str(tmp_path / 'cloud'), key='linux-amd64')

        assert raised.value.kind == 'absent'

    def test_no_rmapi_at_all_says_how_to_install_it(self, cloud_module, tmp_path):
        with pytest.raises(cloud_module.CloudError) as raised:
            cloud_module.resolve_program('', str(tmp_path), key='linux-amd64')

        assert raised.value.kind == 'absent'
        assert 'Install rmapi' in str(raised.value)


class TestPairing:
    """Intent: the code goes to rmapi on its standard input, the connection file is private,
    and a failed pairing leaves nothing behind."""

    CODE = 'cktmofvl'

    def test_the_code_is_sent_on_stdin_only(self, cloud_module, tmp_path):
        fake, client = make_client(cloud_module, tmp_path, [
            rule(['ls'], stdout=fixture('pair_wrong_code.txt')[:0], write_config=True)])

        client.pair('  ' + self.CODE + ' ')

        call, = fake.calls()
        assert call['args'] == ['ls']
        assert call['stdin'] == self.CODE + '\n'
        assert self.CODE not in ' '.join(call['args'])
        assert not any(self.CODE in value for value in call['env'].values())
        assert call['config'] == client.config_file

    def test_the_connection_file_is_private_and_counts_as_paired(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [rule(['ls'], write_config=True)])

        client.pair(self.CODE)

        assert cloud_module.is_paired(client.config_file)
        if os.name != 'nt':
            assert os.stat(client.config_file).st_mode & 0o777 == 0o600
            assert os.stat(os.path.dirname(client.config_file)).st_mode & 0o022 == 0

    @pytest.mark.parametrize('code', ['', 'abc', 'abcdefghi', 'abcd efg', 'abcdefg!'])
    def test_a_code_that_is_not_8_characters_never_reaches_rmapi(self, cloud_module, tmp_path, code):
        fake, client = make_client(cloud_module, tmp_path, [])

        with pytest.raises(cloud_module.CloudError) as raised:
            client.pair(code)

        assert raised.value.kind == 'bad_code'
        assert fake.calls() == []

    def test_a_refused_code_leaves_no_connection_file(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [
            rule(['ls'], stdout='Enter one-time code: ', stderr=fixture('pair_wrong_code.txt'), rc=1)])

        with pytest.raises(cloud_module.CloudError) as raised:
            client.pair(self.CODE)

        assert raised.value.kind == 'bad_code'
        assert not os.path.exists(client.config_file)

    def test_a_failure_after_rmapi_saved_the_device_keeps_the_file(self, cloud_module, tmp_path):
        # rmapi saves the device token, then its follow-up listing fails: the
        # code is spent and the device registered, so the connection must stay.
        _, client = make_client(cloud_module, tmp_path, [
            rule(['ls'], stderr='request failed with status 429', rc=1, write_config=True)])

        with pytest.raises(cloud_module.CloudError) as raised:
            client.pair(self.CODE)

        assert raised.value.kind == 'rate_limited'
        assert cloud_module.is_paired(client.config_file)
        if os.name != 'nt':
            assert os.stat(client.config_file).st_mode & 0o777 == 0o600

    def test_a_network_failure_before_any_token_leaves_no_file(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [
            rule(['ls'], stderr=fixture('network_unreachable.stderr'), rc=1)])

        with pytest.raises(cloud_module.CloudError) as raised:
            client.pair(self.CODE)

        assert raised.value.kind == 'network'
        assert not os.path.exists(client.config_file)

    def test_pairing_twice_asks_to_dissociate_first(self, cloud_module, tmp_path):
        fake, client = make_client(cloud_module, tmp_path, [rule(['ls'], write_config=True)])
        client.pair(self.CODE)

        with pytest.raises(cloud_module.CloudError) as raised:
            client.pair('abcdefgh')

        assert 'Dissociate' in str(raised.value)
        assert len(fake.calls()) == 1

    def test_dissociating_deletes_the_file(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [rule(['ls'], write_config=True)])
        client.pair(self.CODE)

        assert cloud_module.unpair(client.config_file) is True

        assert not cloud_module.is_paired(client.config_file)
        assert cloud_module.unpair(client.config_file) is False

    @pytest.mark.parametrize('text, paired', [
        ('devicetoken: abc\nusertoken: def\n', True),
        ('devicetoken: ""\nusertoken: def\n', False),
        ('usertoken: def\n', False),
        ('', False),
    ])
    def test_paired_means_the_file_holds_a_device_token(self, cloud_module, tmp_path, text, paired):
        path = tmp_path / 'rmapi.conf'
        path.write_text(text)

        assert cloud_module.is_paired(str(path)) is paired


class TestSending:
    """Intent: folders are created one level at a time, the id comes from stat, a replace uses
    put --content-only, and --force or rm are never run."""

    FOLDER = '/Livres/Science-fiction'

    def rules(self, **overrides):
        base = [
            rule(['-ni', 'mkdir', '*'], stdout=fixture('mkdir_existing.stdout')),
            rule(['-ni', 'put', '*', self.FOLDER], stdout=fixture('put_ok.stdout')),
            rule(['-ni', 'put', '--content-only', '*', self.FOLDER], stdout=fixture('put_replace.stdout')),
            rule(['-ni', '-json', 'stat', self.FOLDER + '/' + NAME], stdout=fixture('stat.json')),
        ]
        return overrides.get('rules', base)

    def test_a_new_book_creates_each_folder_then_puts_and_returns_the_id(self, cloud_module, tmp_path):
        pdf = make_pdf(tmp_path / 'book.pdf', 3)
        fake, client = make_client(cloud_module, tmp_path, self.rules())

        uuid = client.send_document(str(pdf), NAME, self.FOLDER)

        assert uuid == DOCUMENT_ID
        commands = [c['args'] for c in fake.calls()]
        staged = commands[2][2]
        assert commands == [
            ['-ni', 'mkdir', '/Livres'],
            ['-ni', 'mkdir', '/Livres/Science-fiction'],
            ['-ni', 'put', staged, self.FOLDER],
            ['-ni', '-json', 'stat', self.FOLDER + '/' + NAME],
        ]
        assert os.path.basename(staged) == NAME + '.pdf'
        assert fake.calls()[2]['files'][staged] == pdf.stat().st_size

    def test_the_staged_copy_is_removed_afterwards(self, cloud_module, tmp_path):
        pdf = make_pdf(tmp_path / 'book.pdf', 1)
        fake, client = make_client(cloud_module, tmp_path, self.rules())

        client.send_document(str(pdf), NAME, self.FOLDER)

        staged = [c['args'][2] for c in fake.calls() if c['args'][1] == 'put'][0]
        assert not os.path.exists(os.path.dirname(staged))

    def test_a_replace_uses_content_only_and_creates_no_folder(self, cloud_module, tmp_path):
        pdf = make_pdf(tmp_path / 'book.pdf', 3)
        fake, client = make_client(cloud_module, tmp_path, self.rules())

        uuid = client.send_document(str(pdf), NAME, self.FOLDER, replace=True)

        assert uuid == DOCUMENT_ID
        commands = [c['args'] for c in fake.calls()]
        assert [c[1] for c in commands] == ['put', '-json']
        assert commands[0][:3] == ['-ni', 'put', '--content-only']

    def test_no_run_ever_uses_force_or_removal(self, cloud_module, tmp_path):
        pdf = make_pdf(tmp_path / 'book.pdf', 1)
        rules = self.rules() + [rule(['-ni', '-json', 'find', '/'], stdout=fixture('find.json'))]
        fake, client = make_client(cloud_module, tmp_path, rules)

        client.send_document(str(pdf), NAME, self.FOLDER)
        client.send_document(str(pdf), NAME, self.FOLDER, replace=True)
        client.list_folders()

        words = {word for call in fake.calls() for word in call['args']}
        assert not words & {'--force', '-f', 'rm', 'rmdir'}

    def test_the_wrapper_refuses_to_run_a_forbidden_command(self, cloud_module, tmp_path):
        fake, client = make_client(cloud_module, tmp_path, [])

        for arguments in (['rm', '/x'], ['put', '--force', 'a', '/b']):
            with pytest.raises(ValueError):
                client._run(arguments)

        assert fake.calls() == []

    def test_a_name_that_exists_is_refused_with_its_message(self, cloud_module, tmp_path):
        pdf = make_pdf(tmp_path / 'book.pdf', 1)
        rules = self.rules()
        rules[1] = rule(['-ni', 'put', '*', self.FOLDER], stderr=fixture('put_duplicate.stderr'), rc=1)
        fake, client = make_client(cloud_module, tmp_path, rules)

        with pytest.raises(cloud_module.CloudError) as raised:
            client.send_document(str(pdf), NAME, self.FOLDER)

        assert raised.value.kind == 'exists'
        assert [c['args'][1] for c in fake.calls()] == ['mkdir', 'mkdir', 'put']

    def test_slashes_and_forbidden_characters_in_a_name_are_replaced(self, cloud_module):
        assert cloud_module.clean_document_name('AC/DC: "Live"?') == 'AC-DC- -Live--'
        assert cloud_module.clean_document_name(' .. ') == 'book'
        assert len(cloud_module.clean_document_name('x' * 400)) == 150

    @pytest.mark.parametrize('path, expected', [
        ('', '/'), ('/', '/'), ('Livres', '/Livres'), ('//Livres//SF/', '/Livres/SF'),
        ('\\Livres\\SF', '/Livres/SF'),
    ])
    def test_folder_paths_are_normalized(self, cloud_module, path, expected):
        assert cloud_module.normalize_folder(path) == expected

    def test_a_document_that_is_not_in_the_cloud_afterwards_is_an_error(self, cloud_module, tmp_path):
        pdf = make_pdf(tmp_path / 'book.pdf', 1)
        rules = self.rules()
        rules[3] = rule(['-ni', '-json', 'stat', self.FOLDER + '/' + NAME],
                        stderr=fixture('stat_missing.stderr'), rc=1)
        _, client = make_client(cloud_module, tmp_path, rules)

        with pytest.raises(cloud_module.CloudError) as raised:
            client.send_document(str(pdf), NAME, self.FOLDER)

        assert 'not in the cloud' in str(raised.value)


class TestFindDocument:
    """Intent: a book already in the cloud is found by its path and its id is returned."""

    def test_found_document(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'stat', '/Livres/' + NAME], stdout=fixture('stat.json'))])

        assert client.find_document(NAME, '/Livres') == {'uuid': DOCUMENT_ID, 'name': NAME}

    def test_missing_document_is_none(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'stat', '/' + NAME], stderr=fixture('stat_missing.stderr'), rc=1)])

        assert client.find_document(NAME, '/') is None

    def test_a_folder_with_the_name_is_a_conflict(self, cloud_module, tmp_path):
        folder = json.loads(fixture('stat.json'))
        folder['Type'] = 'CollectionType'
        _, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'stat', '/' + NAME], stdout=json.dumps(folder))])

        with pytest.raises(cloud_module.CloudError) as raised:
            client.find_document(NAME, '/')

        assert raised.value.kind == 'conflict'

    def test_other_failures_are_not_taken_for_missing(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'stat', '/' + NAME], stderr='request failed with status 429', rc=1)])

        with pytest.raises(cloud_module.CloudError) as raised:
            client.find_document(NAME, '/')

        assert raised.value.kind == 'rate_limited'


class TestRunningRmapi:
    """Intent: each rmapi call has a time limit, never waits on input, and failures to
    start say what to do."""

    def test_a_call_that_takes_too_long_is_stopped(self, cloud_module, tmp_path):
        _, client = make_client(cloud_module, tmp_path, [rule(['-ni', '-json', 'find', '/'], sleep=5)],
                                timeout=0.5)

        with pytest.raises(cloud_module.CloudError) as raised:
            client.list_folders()

        assert raised.value.kind == 'timeout'

    def test_rmapi_that_is_missing_is_reported_as_absent(self, cloud_module, tmp_path):
        client = cloud_module.Rmapi(str(tmp_path / 'nope'), str(tmp_path / 'rmapi.conf'))

        with pytest.raises(cloud_module.CloudError) as raised:
            client.list_folders()

        assert raised.value.kind == 'absent'

    def test_a_program_that_cannot_run_says_so(self, cloud_module, tmp_path):
        program = tmp_path / 'rmapi'
        program.write_text('#!/bin/sh\n')
        client = cloud_module.Rmapi(str(program), str(tmp_path / 'rmapi.conf'))

        with pytest.raises(cloud_module.CloudError) as raised:
            client.list_folders()

        assert raised.value.kind == 'cannot_run'

    def test_the_connection_file_is_the_plugins_own_and_never_the_users(self, cloud_module, tmp_path, monkeypatch):
        monkeypatch.setenv('RMAPI_CONFIG', str(tmp_path / 'users-own.conf'))
        fake, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'find', '/'], stdout=fixture('find.json'))])

        client.list_folders()

        assert fake.calls()[0]['config'] == client.config_file

    def test_a_program_that_changed_since_it_was_checked_is_not_run(self, cloud_module, tmp_path):
        import hashlib
        fake, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'find', '/'], stdout=fixture('find.json'))])
        client.program_sha256 = hashlib.sha256(open(client.program, 'rb').read()).hexdigest()

        client.list_folders()
        with open(client.program, 'a') as f:
            f.write('# changed after the check\n')
        with pytest.raises(cloud_module.CloudError) as raised:
            client.list_folders()

        assert raised.value.kind == 'digest'
        assert len(fake.calls()) == 1

    def test_rmapi_is_never_left_waiting_for_a_code(self, cloud_module, tmp_path):
        fake, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'find', '/'], stdout=fixture('find.json'))])

        client.list_folders()

        assert fake.calls()[0]['args'][0] == '-ni'
        assert fake.calls()[0]['stdin'] == ''


class TestMakeClient:
    """Intent: a send does not start rmapi when it cannot work, and the settings dialog can show why."""

    def test_not_paired_is_refused_before_rmapi_runs(self, cloud_module, tmp_path):
        mine = tmp_path / 'rmapi'
        mine.write_text('x')

        with pytest.raises(cloud_module.CloudError) as raised:
            cloud_module.make_client(str(mine), directory=str(tmp_path / 'cloud'))

        assert raised.value.kind == 'unpaired'

    def test_the_downloaded_program_is_checked_against_its_pin_at_every_run_but_a_set_path_is_not(
            self, cloud_module, tmp_path, monkeypatch):
        import hashlib
        from conftest import plugin_module
        install = plugin_module('rmapi_install')
        content = b'#!/bin/sh\n'
        monkeypatch.setattr(install, 'platform_key', lambda: 'linux-amd64')
        monkeypatch.setattr(install, 'PINS', {'linux-amd64': ('a', 'x', 'rmapi', hashlib.sha256(content).hexdigest())})
        directory = tmp_path / 'cloud'
        program = directory / 'rmapi' / install.RMAPI_VERSION / 'rmapi'
        program.parent.mkdir(parents=True)
        program.write_bytes(content)
        (directory / 'rmapi.conf').write_text('devicetoken: abc\n')

        installed = cloud_module.make_client('', directory=str(directory))
        mine = tmp_path / 'mine'
        mine.write_text('x')
        chosen = cloud_module.make_client(str(mine), directory=str(directory))

        assert installed.program_sha256 == hashlib.sha256(content).hexdigest()
        assert chosen.program_sha256 is None

    def test_status_reports_the_problem_and_the_pairing(self, cloud_module, tmp_path):
        state = cloud_module.status(str(tmp_path / 'nope'), directory=str(tmp_path / 'cloud'))

        assert state['program'] is None
        assert 'path in the settings' in state['problem']
        assert state['paired'] is False


WELLS = '27bbe29f-59c7-4122-94bd-605ddde9e639'
VERNE = '5d1f0a52-3c0e-4b0e-8d6a-1f6c4c3b7a10'


class TestReadingPositions:
    """Intent: Sync Reading Positions in cloud mode reads each book's current page from
    `rmapi -json find /` (currentPage counts from 0), only in the chosen folder.
    The fixture is the real find output with currentPage and modifiedClient set as a
    tablet saves them (a server without a tablet leaves currentPage at 0)."""

    def test_documents_of_the_folder_have_their_page_counted_from_one_and_their_date(self, cloud_module):
        documents = cloud_module.parse_documents(fixture('find_with_positions.json'), '/Livres/Science-fiction')

        assert documents == [
            {'uuid': WELLS, 'title': NAME, 'page': 42,
             'last_read': datetime(2026, 12, 25, 9, 30, 12, tzinfo=timezone.utc)},
            {'uuid': VERNE, 'title': 'Verne-1 Vingt mille lieues sous les mers - Jules Verne', 'page': 120,
             'last_read': datetime(2026, 12, 24, 20, 14, 40, tzinfo=timezone.utc)},
        ]

    def test_a_book_never_opened_is_on_page_one(self, cloud_module):
        documents = cloud_module.parse_documents(fixture('find_with_positions.json'), '/')

        assert [(d['title'], d['page']) for d in documents] == [('Livre à la racine', 1)]

    def test_a_trashed_document_and_another_folders_documents_are_left_out(self, cloud_module):
        titles = [d['title'] for d in cloud_module.parse_documents(fixture('find_with_positions.json'), '/Livres')]

        assert titles == ['Dune - Frank Herbert']

    def test_an_unknown_folder_is_reported(self, cloud_module):
        with pytest.raises(cloud_module.CloudError) as error:
            cloud_module.parse_documents(fixture('find_with_positions.json'), '/Absent')

        assert error.value.kind == 'missing'

    def test_an_empty_or_unreadable_date_is_no_date(self, cloud_module):
        assert cloud_module._parse_time('') is None
        assert cloud_module._parse_time('yesterday') is None

    def test_the_client_runs_find_and_returns_the_folders_documents(self, cloud_module, tmp_path):
        fake, client = make_client(cloud_module, tmp_path, [
            rule(['-ni', '-json', 'find', '/'], stdout=fixture('find_with_positions.json'))])

        documents = client.list_documents('/Livres/Science-fiction')

        assert [d['page'] for d in documents] == [42, 120]
        assert [c['args'] for c in fake.calls()] == [['-ni', '-json', 'find', '/']]


class TestProgress:
    """Intent: progress comes from the page count the plugin kept when it sent the PDF,
    since the cloud leaves pageCount at 0 until the tablet opens the book. A book sent
    before that falls back to the desktop app's .content, and else has a page but no
    percentage."""

    def documents(self, cloud_module):
        return cloud_module.parse_documents(fixture('find_with_positions.json'), '/Livres/Science-fiction')

    def test_progress_uses_the_kept_page_count(self, cloud_module):
        documents = cloud_module.add_progress(self.documents(cloud_module), {WELLS: 168, VERNE: 480})

        assert [(d['total_pages'], d['progress']) for d in documents] == [(168, 25.0), (480, 25.0)]

    def test_a_book_sent_before_falls_back_to_the_desktop_content_file(self, cloud_module, tmp_path):
        (tmp_path / (WELLS + '.content')).write_text(json.dumps({'pageCount': 84, 'fileType': 'pdf'}))

        documents = cloud_module.add_progress(self.documents(cloud_module), {VERNE: 480}, str(tmp_path))

        assert (documents[0]['total_pages'], documents[0]['progress']) == (84, 50.0)

    def test_a_book_with_no_known_page_count_has_a_page_and_no_percentage(self, cloud_module, tmp_path):
        (tmp_path / (WELLS + '.content')).write_text(json.dumps({'pageCount': 0}))

        documents = cloud_module.add_progress(self.documents(cloud_module), {}, str(tmp_path))

        assert [(d['page'], d['total_pages'], d['progress']) for d in documents] == [
            (42, 0, None), (120, 0, None)]

    def test_a_missing_desktop_folder_is_no_page_count(self, cloud_module, tmp_path):
        documents = cloud_module.add_progress(self.documents(cloud_module), {}, str(tmp_path / 'none'))

        assert documents[0]['progress'] is None
