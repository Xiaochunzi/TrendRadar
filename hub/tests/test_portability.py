import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import tarfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hub import runtime
from hub import cli


class PortabilityTests(unittest.TestCase):
    def test_relative_paths_and_environment_override(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'HUB_STATE_DIR':d,'READER_PORT':'19991'},clear=True):
            Path(d,'settings.json').write_text(json.dumps({'reader_data':'local/my-reader','engine_port':19992,'creators_enabled':True}))
            env,_=runtime.environment()
            self.assertEqual(env['READER_PORT'],'19991')
            self.assertEqual(env['READER_ENGINE_PORT'],'19992')
            self.assertEqual(env['READER_ENGINE_ENABLED'],'1')
            self.assertEqual(env['READER_DATA'],str((runtime.ROOT/'local/my-reader').resolve()))
            self.assertEqual(env['READER_PROXY'],'')
            self.assertEqual(env['DLS_MEDIA_PYTHON'],str(runtime.python_in(runtime.state_dir()/'venvs/media')))

    def test_initializer_preserves_existing_preferences(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'HUB_STATE_DIR':d},clear=True):
            settings=Path(d,'settings.json');settings.write_text('{"reader_port":19993}')
            cli.init();cli.init()
            self.assertEqual(json.loads(settings.read_text())['reader_port'],19993)
            self.assertTrue(Path(d,'config/custom/ai/personal-four-topics.txt').is_file())

    def test_hermes_optional_and_direct_connections(self):
        source=runtime.ROOT/'hub/creators/src/douyin_live_sense/capture_clients.py'
        spec=importlib.util.spec_from_file_location('capture_client_config_test',source)
        m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'DLS_HERMES_HOME':d},clear=True):
            c,_=m.hermes_config();self.assertEqual(c,{})
            with patch.dict(os.environ,{'FLOMO_MCP_URL':'https://example.com/mcp','FLOMO_MCP_HEADERS_JSON':'{"Authorization":"Bearer test"}',
                                      'AI_API_KEY':'test','AI_API_BASE':'https://example.com/v1','AI_MODEL':'openai/deepseek-test'}):
                c,e=m.hermes_config()
                self.assertEqual(c['mcp_servers']['flomo']['url'],'https://example.com/mcp')
                self.assertEqual(c['model']['default'],'deepseek-test')
                self.assertEqual(c['providers']['hub']['key_env'],'AI_API_KEY')

    def test_same_state_cannot_start_two_supervisors(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'hub.lock';lock=cli.exclusive_lock(path)
            try:
                with self.assertRaises(SystemExit):cli.exclusive_lock(path)
            finally:lock.close()
            cli.exclusive_lock(path).close()

    def test_interest_and_prompt_follow_config_directory(self):
        from trendradar.ai.filter import AIFilter
        from trendradar.ai.prompt_loader import load_prompt_template
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CONFIG_PATH':str(Path(d)/'config.yaml')}):
            p=Path(d)/'custom/ai/personal-four-topics.txt';p.parent.mkdir(parents=True)
            p.write_text('my four topics')
            self.assertEqual(object.__new__(AIFilter).load_interests_content(p.name),'my four topics')
            p=Path(d)/'ai_filter/prompt.txt';p.parent.mkdir()
            p.write_text('[system]\nsystem text\n[user]\nuser text')
            self.assertEqual(load_prompt_template('prompt.txt','ai_filter'),('system text','user text'))

    def test_private_backup_uses_sqlite_snapshot_and_excludes_credentials(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'HUB_STATE_DIR':str(Path(d)/'state')},clear=True):
            folder=Path(d)/'state/reader';folder.mkdir(parents=True)
            with sqlite3.connect(folder/'reader.sqlite3') as db:
                db.execute('CREATE TABLE sample(value)');db.execute('INSERT INTO sample VALUES (1)')
            (folder/'settings.json').write_text('{"flomo_webhook":"private"}')
            research=folder/'research';research.mkdir()
            with sqlite3.connect(research/'reports.sqlite3') as db:
                db.execute('CREATE TABLE sample(value)');db.execute('INSERT INTO sample VALUES (2)')
            (research/'text.txt').write_text('private report cache')
            nutrition=folder/'nutrition';nutrition.mkdir()
            with sqlite3.connect(nutrition/'nutrition.sqlite3') as db:
                db.execute('CREATE TABLE sample(value)');db.execute('INSERT INTO sample VALUES (3)')
            (nutrition/'papers').mkdir()
            (nutrition/'papers/source.xml').write_text('<article>private evidence cache</article>')
            audio=folder/'audio';audio.mkdir()
            with sqlite3.connect(audio/'audio.sqlite3') as db:
                db.execute('CREATE TABLE sample(value)');db.execute('INSERT INTO sample VALUES (4)')
            (audio/'files').mkdir();(audio/'files/test.mp3').write_bytes(b'private-audio-cache')
            output=Path(d)/'private.tar.gz'
            cli.backup(SimpleNamespace(output=str(output)))
            with tarfile.open(output) as tar:
                names=tar.getnames()
                self.assertIn('state/reader/reader.sqlite3',names)
                self.assertEqual(names.count('state/reader/research/reports.sqlite3'),1)
                self.assertIn('state/reader/research/text.txt',names)
                self.assertEqual(names.count('state/reader/nutrition/nutrition.sqlite3'),1)
                self.assertIn('state/reader/nutrition/papers/source.xml',names)
                self.assertEqual(names.count('state/reader/audio/audio.sqlite3'),1)
                self.assertIn('state/reader/audio/files/test.mp3',names)
                snapshot=tar.extractfile('state/reader/nutrition/nutrition.sqlite3').read()
                restored=Path(d)/'restored.sqlite3';restored.write_bytes(snapshot)
                with sqlite3.connect(restored) as db:
                    self.assertEqual(db.execute('SELECT value FROM sample').fetchone()[0],3)
                self.assertFalse(any('settings.json' in n or '.env' in n or 'cookie' in n for n in names))

    def test_legacy_configuration_paths_keep_working(self):
        from trendradar.ai import filter as filters, prompt_loader
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CONFIG_PATH':str(Path(d)/'local/config.yaml')}):
            original=Path(d)/'config/custom/ai/legacy.txt';original.parent.mkdir(parents=True)
            original.write_text('legacy interests')
            with patch.object(filters,'__file__',str(Path(d)/'trendradar/ai/filter.py')):
                self.assertEqual(object.__new__(filters.AIFilter).load_interests_content('legacy.txt'),'legacy interests')
            original=Path(d)/'config/ai_filter/prompt.txt';original.parent.mkdir()
            original.write_text('[user]\nlegacy prompt')
            with patch.object(prompt_loader,'_CONFIG_ROOT',Path(d)/'config'):
                self.assertEqual(prompt_loader.load_prompt_template('prompt.txt','ai_filter'),('','[user]\nlegacy prompt'))


if __name__=='__main__':unittest.main()
