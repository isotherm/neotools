from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from neotools import commands, device
from neotools.cli import cli
from neotools.message import Message, MessageConst
from neotools.text_file import import_text_to_as3000, import_text_to_neo
from functools import partial
from neotools.text_file import read_character_map_file, character_map_name_to_filepath

character_map = read_character_map_file(character_map_name_to_filepath('default'))
import_text_to_neo = partial(import_text_to_neo, character_map=character_map)
import_text_to_as3000 = partial(import_text_to_as3000, character_map=character_map)
from neotools.util import NeotoolsError


# Reviewed private ROM version-record anchors (not firmware byte fixtures):
# AS3000 3.01: SHA256 732dca63399d883071ce41cc07ad352fa19c506b7b8c307ace16d5c53e6f8708, offset 3ffc0.
# Neo 3.01: SHA256 5f550e48ad36892ee5f5a067e8c1b87f6bf504b6cb2c2dfc4098776fa8831a3d, offset 3ffc0.
# Neo 3.15: SHA256 32fe55bb50c1b58326bd303f14973b8402ddf8bf6662b210e4d5e9f931c7e6c0, offset 5ffc0.
# System version revisions overlap. Names occupy bytes 6..24, padded to 19.
def version_record(name, minor=1):
    record = bytearray(64)
    record[4:6] = bytes([3, minor])
    record[6:25] = name.encode('ascii').ljust(18, b' ') + b'\0'
    return bytes(record)


class FirmwarePeer:
    def __init__(self, record):
        self.record = record
        self.events = []

    def dialogue_start(self):
        self.events.append('start')

    def dialogue_end(self):
        self.events.append('end')

    def read(self, size):
        assert size == 64
        self.events.append('version')
        return self.record


def version_reply(monkeypatch, record, size=64, checksum=None):
    def reply(peer, request, expected):
        assert request.command() == MessageConst.REQUEST_VERSION
        assert expected == MessageConst.RESPONSE_VERSION
        return Message(MessageConst.RESPONSE_VERSION, [
            (size, 1, 4), (sum(record) & 0xffff if checksum is None else checksum, 5, 2)])
    monkeypatch.setattr(device, 'send_message', reply)


@pytest.mark.parametrize('name,minor,expected', [
    ('System 3', 1, 'as3000'),
    ('System 3 Neo', 1, 'neo'),
    ('System 3 Neo', 0x11, 'neo'),
])
def test_detects_verified_firmware_names_not_revision(monkeypatch, name, minor, expected):
    record = version_record(name, minor)
    version_reply(monkeypatch, record)
    peer = FirmwarePeer(record)
    assert device.get_text_profile(peer) == expected
    assert peer.events == ['start', 'version', 'end']


@pytest.mark.parametrize('profile', ['auto', 'neo', 'as3000'])
@pytest.mark.parametrize('name', ['System 3', 'System 3 Neo'])
@pytest.mark.parametrize('new_file', [False, True])
def test_upload_autodetection_and_overrides(monkeypatch, profile, name, new_file):
    record = version_record(name)
    peer = FirmwarePeer(record)
    version_reply(monkeypatch, record)
    writes = []
    attrs = SimpleNamespace(file_index=1)
    lookups = iter([None if new_file else attrs, attrs])

    @contextmanager
    def connect():
        yield peer

    def write(data):
        peer.events.append('write')
        writes.append(data)

    monkeypatch.setattr(commands.Device, 'connect', connect)
    monkeypatch.setattr(commands.file, 'get_file_by_name_or_space', lambda *a: next(lookups))
    monkeypatch.setattr(commands.file, 'create_file', lambda d, n, p, data, app: write(data))
    monkeypatch.setattr(commands.file, 'raw_write_file', lambda d, data, *a: write(data))
    monkeypatch.setattr(commands.file, 'raw_read_file', lambda *a: writes[-1])
    # Long input makes the profiles observably different (Neo wrapping hints).
    text = 'hello world ' * 12
    if profile == 'auto':
        commands.write_file.__wrapped__(None, 'Example', text, None, None)
        expected = import_text_to_as3000 if name == 'System 3' else import_text_to_neo
        assert peer.events.index('version') < peer.events.index('write')
    else:
        commands.write_file.__wrapped__(None, 'Example', text, None, None, text_profile=profile)
        expected = import_text_to_as3000 if profile == 'as3000' else import_text_to_neo
        assert 'version' not in peer.events
    assert writes == [expected(text)]


@pytest.mark.parametrize('problem', ['unknown', 'checksum', 'size', 'truncated'])
def test_invalid_detection_stops_before_file_access(monkeypatch, problem):
    record = version_record('Other' if problem == 'unknown' else 'System 3')
    peer = FirmwarePeer(record[:-1] if problem == 'truncated' else record)
    version_reply(monkeypatch, record, size=63 if problem == 'size' else 64,
                  checksum=0 if problem == 'checksum' else None)

    @contextmanager
    def connect():
        yield peer

    def unexpected(*args):
        raise AssertionError('No file access after invalid model detection')

    monkeypatch.setattr(commands.Device, 'connect', connect)
    monkeypatch.setattr(commands.file, 'get_file_by_name_or_space', unexpected)
    with pytest.raises(NeotoolsError):
        commands.write_file.__wrapped__(None, 'Example', 'text', None, None)


def test_cli_defaults_to_auto_and_preserves_explicit_override(tmp_path, monkeypatch):
    path = tmp_path / 'text.txt'
    path.write_text('hello')
    calls = []
    monkeypatch.setattr(commands, 'write_file', lambda *a, **kw: calls.append(kw))
    for args, expected in [([], 'auto'), (['--text-profile', 'neo'], 'neo'),
                           (['--text-profile', 'as3000'], 'as3000')]:
        result = CliRunner().invoke(cli, ['files', 'write', str(path), 'Example'] + args)
        assert result.exit_code == 0, result.output
        assert calls[-1]['text_profile'] == expected


def test_connection_does_not_swallow_detection_errors(monkeypatch):
    monkeypatch.setattr(device.Device, 'find', lambda: SimpleNamespace(idProduct=0xbd01))
    monkeypatch.setattr(device.Device, 'init', lambda *a: None)
    monkeypatch.setattr(device.Device, 'dispose', lambda *a: None)
    with pytest.raises(NeotoolsError, match='Unknown firmware'):
        with device.Device.connect():
            raise NeotoolsError('Unknown firmware')
