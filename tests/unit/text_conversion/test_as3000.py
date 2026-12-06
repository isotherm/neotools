import pytest
from click.testing import CliRunner
from neotools.text_file import import_text_to_neo, import_text_to_as3000
from functools import partial
from neotools.cli import cli
from neotools import commands
from neotools.text_file import read_character_map_file, character_map_name_to_filepath

character_map = read_character_map_file(character_map_name_to_filepath('default'))
import_text_to_neo = partial(import_text_to_neo, character_map=character_map)
import_text_to_as3000 = partial(import_text_to_as3000, character_map=character_map)


def test_binary_text_is_rejected_before_conversion():
    for converter in (import_text_to_neo, import_text_to_as3000):
        with pytest.raises(TypeError, match='decode file bytes'):
            converter(b'Letters must not become zeroes')


def test_as3000_controls_and_literals_are_not_neo_layout_hints():
    raw = import_text_to_as3000('A' * 100 + ' \tB\r\nC½⅓ΩπÉ■')
    expected = b'A' * 100 + b' \tB\rC\xb0\xbd\xb0\x11\x1d\x9d\xc9\0'
    assert raw == expected + b'\xa7' * (256-len(expected))
    with pytest.raises(ValueError, match='Unsupported glyph'):
        import_text_to_as3000('unrepresentable: 😀')


def test_cli_decodes_utf8_before_text_conversion(tmp_path, monkeypatch):
    path = tmp_path / 'example.txt'
    path.write_bytes(b'\xef\xbb\xbfA\xc3\x89\r\nB')
    calls = []
    monkeypatch.setattr(commands, 'write_file', lambda *a, **kw: calls.append((a, kw)))
    result = CliRunner().invoke(cli, ['files', 'write', str(path), 'Example', '--text-profile', 'as3000'])
    assert result.exit_code == 0, result.output
    assert calls[-1][0][2] == 'AÉ\nB'
    assert calls[-1][1]['text_profile'] == 'as3000'


def test_write_requires_exact_readback_even_after_successful_upload(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from neotools.util import NeotoolsError
    class FakeDevice:
        def dialogue_start(self): pass
        def dialogue_end(self): pass
    @contextmanager
    def connect():
        yield FakeDevice()
    attrs = SimpleNamespace(file_index=1)
    writes = []
    monkeypatch.setattr(commands.Device, 'connect', connect)
    monkeypatch.setattr(commands.file, 'get_file_by_name_or_space', lambda *a: attrs)
    monkeypatch.setattr(commands.file, 'raw_write_file', lambda device, data, *a: writes.append(data))
    monkeypatch.setattr(commands.file, 'raw_read_file', lambda *a: b'not the file we wrote')
    with pytest.raises(NeotoolsError, match='readback differs'):
        commands.write_file.__wrapped__(None, 'Example', 'opp', None, None, text_profile='as3000')
    assert writes == [b'opp' + b'\xa7' * 253]
    monkeypatch.setattr(commands.file, 'raw_read_file', lambda *a: writes[-1])
    commands.write_file.__wrapped__(None, 'Example', 'opp', None, None, text_profile='as3000')


def test_new_file_uses_encoded_bytes_and_requires_readback(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    class FakeDevice:
        def dialogue_start(self): pass
        def dialogue_end(self): pass
    @contextmanager
    def connect():
        yield FakeDevice()
    lookups = iter([None, SimpleNamespace(file_index=1)])
    writes = []
    monkeypatch.setattr(commands.Device, 'connect', connect)
    monkeypatch.setattr(commands.file, 'get_file_by_name_or_space', lambda *a: next(lookups))
    monkeypatch.setattr(commands.file, 'create_file', lambda device, name, password, data, applet: writes.append(data))
    monkeypatch.setattr(commands.file, 'raw_read_file', lambda *a: writes[-1])
    commands.write_file.__wrapped__(None, 'Example', 'opp', None, None, text_profile='as3000')
    assert writes == [b'opp' + b'\xa7' * 253]


def test_invalid_input_is_rejected_before_connecting(monkeypatch):
    def unexpected_connection():
        raise AssertionError('USB must not open for invalid input')
    monkeypatch.setattr(commands.Device, 'connect', unexpected_connection)
    with pytest.raises(ValueError, match='Unknown text profile'):
        commands.write_file.__wrapped__(None, 'Example', 'text', None, None, text_profile='invalid')
    with pytest.raises(ValueError, match='Unsupported glyph'):
        commands.write_file.__wrapped__(None, 'Example', '😀', None, None, text_profile='as3000')
