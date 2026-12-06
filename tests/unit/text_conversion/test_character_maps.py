from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from neotools import commands
from neotools.cli import cli
from neotools.text_file import character_map_name_to_filepath, read_character_map_file


@pytest.mark.parametrize('profile', ['neo', 'as3000'])
@pytest.mark.parametrize('selection', ['en', 'ua-mac', 'ua-pc', 'file'])
def test_selected_map_reaches_uploaded_bytes(monkeypatch, tmp_path, profile, selection):
    if selection == 'file':
        # Authored custom map: prove both ordinary and escaped glyph handling.
        source = read_character_map_file(character_map_name_to_filepath('default'))
        glyphs = list(source['neo_to_unicode'])
        glyphs[0xc0], glyphs[0xa2] = '☃', '☂'
        path = tmp_path / 'custom.txt'
        path.write_text('\n'.join(glyphs) + '\n', encoding='utf-8')
        name, text, expected = None, '☃☂', b'\xc0\xb0\xa2\xb0'
    else:
        name, path = selection, None
        selected = read_character_map_file(character_map_name_to_filepath(name))
        text = selected['neo_to_unicode'][0xc0]
        # All these packaged maps have a distinct ordinary glyph at C0.
        assert selected['unicode_to_neo'][text] == 0xc0
        expected = b'\xc0'
    writes = []
    attrs = SimpleNamespace(file_index=1)

    class Peer:
        def dialogue_start(self): pass
        def dialogue_end(self): pass

    @contextmanager
    def connect():
        yield Peer()

    monkeypatch.setattr(commands.Device, 'connect', connect)
    monkeypatch.setattr(commands, 'get_text_profile', lambda peer: profile)
    monkeypatch.setattr(commands.file, 'get_file_by_name_or_space', lambda *a: attrs)
    monkeypatch.setattr(commands.file, 'raw_write_file', lambda d, data, *a: writes.append(data))
    monkeypatch.setattr(commands.file, 'raw_read_file', lambda *a: writes[-1])
    commands.write_file.__wrapped__(None, 'Example', text, name, path)
    assert writes == [expected + b'\xa7' * (256 - len(expected))]


@pytest.mark.parametrize('option', ['--charmap', '--charmap_path'])
def test_cli_preserves_charset_options(monkeypatch, tmp_path, option):
    source = tmp_path / 'text.txt'
    source.write_text('hello', encoding='utf-8')
    mapping = tmp_path / 'map.txt'
    mapping.write_text('unused by this CLI routing test')
    value = 'ua-pc' if option == '--charmap' else str(mapping)
    calls = []
    monkeypatch.setattr(commands, 'write_file', lambda *a, **kw: calls.append((a, kw)))
    result = CliRunner().invoke(cli, ['files', 'write', str(source), 'Example', option, value])
    assert result.exit_code == 0, result.output
    assert calls[0][0][3:5] == (('ua-pc', None) if option == '--charmap' else (None, value))
    assert calls[0][1]['text_profile'] == 'auto'


def test_binary_applet_upload_skips_text_and_model_detection(monkeypatch, tmp_path):
    source = tmp_path / 'binary.dat'
    payload = b'\xff\x00\r\n\x81\xa7'
    source.write_bytes(payload)
    uploaded = []
    attrs = SimpleNamespace(file_index=1)

    class Peer:
        def dialogue_start(self): pass
        def dialogue_end(self): pass

    @contextmanager
    def connect():
        yield Peer()

    def unexpected(*a):
        raise AssertionError('Binary files must not query text profiles')

    monkeypatch.setattr(commands.Device, 'connect', connect)
    monkeypatch.setattr(commands, 'get_text_profile', unexpected)
    monkeypatch.setattr(commands.file, 'get_file_by_name_or_space', lambda *a: attrs)
    monkeypatch.setattr(commands.file, 'raw_write_file', lambda d, data, *a: uploaded.append(data))
    monkeypatch.setattr(commands.file, 'raw_read_file', lambda *a: uploaded[-1])
    result = CliRunner().invoke(cli, ['files', 'write', str(source), 'Example', '--applet-id', '0xa123'])
    assert result.exit_code == 0, result.output
    assert uploaded == [payload]
