"""The interface language: catalogues keyed by the English text, as in Orbit Store."""
import ast
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from orbit_play import i18n
from orbit_play.helper import FlowError
from orbit_play.server import Server
from orbit_play.service import Service
from orbit_play.storage import Store

APP = Path(__file__).resolve().parent.parent
GERMAN = {'Stop': 'Stopp', 'PS5 profile: {user}': 'PS5-Profil: {user}', 'Broken {name}': 'Kaputt {nam}',
          'Choose a language from the list.': 'Wähle eine Sprache aus der Liste.', 'Nothing': 'Nichts',
          'Stream ended. Ready when you are.': 'Stream beendet. Bereit, wenn du es bist.', 'Not text': 7}


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        (Path(self.temp.name) / 'de.json').write_text(json.dumps(GERMAN), encoding='utf-8')
        (Path(self.temp.name) / 'fr.json').write_text('{broken', encoding='utf-8')
        (Path(self.temp.name) / 'es.json').write_text('["not", "a", "table"]', encoding='utf-8')
        patcher = patch.object(i18n, 'folder', lambda: Path(self.temp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(i18n.set_language, 'en')
        self.addCleanup(self.temp.cleanup)

    def test_the_english_text_is_the_key_and_the_fallback(self):
        self.assertEqual(i18n.tr('Stop'), 'Stop')
        self.assertEqual(i18n.set_language('de'), 'de')
        self.assertEqual((i18n.language(), i18n.tr('Stop')), ('de', 'Stopp'))
        self.assertEqual(i18n.tr('PS5 profile: {user}', user='Ada'), 'PS5-Profil: Ada')
        self.assertEqual(i18n.tr('No such phrase {n}', n=3), 'No such phrase 3')
        # A translation whose {names} are wrong never hides the message.
        self.assertEqual(i18n.tr('Broken {name}', name='x'), 'Broken x')
        self.assertEqual(i18n.N_('Stop'), 'Stop')
        # Entries that are not text are left out; broken or missing files mean English.
        self.assertNotIn('Not text', i18n.catalogue('de'))
        for code in ('fr', 'es', 'it', 'en', 'xx'):
            self.assertEqual(i18n.catalogue(code), {}, code)
        self.assertEqual(i18n.set_language('xx'), 'en')
        self.assertEqual(i18n.tr('Stop'), 'Stop')

    def test_the_closest_language_is_chosen_for_a_system_tag(self):
        for tag, code in (('de', 'de'), ('de-AT', 'de'), ('de_DE.UTF-8', 'de'), ('pt', 'pt-BR'), ('pt-BR', 'pt-BR'),
                          ('pt-PT', 'pt-PT'), ('pt_AO', 'pt-PT'), ('zh', 'zh-Hans'), ('zh-CN', 'zh-Hans'), ('zh-TW', 'zh-Hant'),
                          ('zh-Hant-HK', 'zh-Hant'), ('zh_MO', 'zh-Hant'), ('no', 'nb'), ('nn-NO', 'nb'), ('nb', 'nb'),
                          ('EN-us', 'en'), ('ar-EG', 'ar'), ('xx', None), ('', None), ('C', None), (None, None), (7, None)):
            self.assertEqual(i18n.match(tag), code, tag)
        self.assertEqual(i18n.system_language(['xx', 'ja-JP', 'de']), 'ja')
        self.assertEqual(i18n.system_language([]), 'en')
        with patch.dict('os.environ', {'LC_ALL': '', 'LC_MESSAGES': 'uk_UA.UTF-8', 'LANG': 'de_DE.UTF-8'}):
            self.assertEqual(i18n.system_language(), 'uk')
        self.assertTrue(i18n.right_to_left('ar'))
        self.assertFalse(i18n.right_to_left('de'))
        self.assertEqual(len(i18n.CODES), len(set(i18n.CODES)))
        self.assertEqual(i18n.CODES[0], 'en')

    def test_the_app_follows_the_computer_until_a_language_is_chosen(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            service = Service(store)
            try:
                self.assertEqual(i18n.language(), 'en')
                service.follow_system(['de-DE', 'en-US'])
                answer = service.languages()
                self.assertEqual((answer['language'], answer['choice'], answer['right_to_left']), ('de', '', False))
                self.assertEqual(answer['catalogue']['Stop'], 'Stopp')
                self.assertIn(['de', 'Deutsch'], answer['languages'])
                self.assertEqual(service.snapshot()['language'], 'de')
                # Messages are made in the language in use, with their values filled in.
                with self.assertRaises(FlowError) as error:
                    service.start('language', {'code': 'xx'})
                self.assertEqual(str(error.exception), 'Wähle eine Sprache aus der Liste.')
                service.start('language', {'code': 'ar'})
                self.assertEqual((i18n.language(), store.load()['language'], service.languages()['right_to_left']), ('ar', 'ar', True))
                # The choice outlives Forget saved connections and the next start; none follows the computer again.
                service.forget({})
                self.assertEqual(store.load()['language'], 'ar')
                i18n.set_language('en')
                again = Service(store)
                self.assertEqual(i18n.language(), 'ar')
                again.follow_system(['de'])
                self.assertEqual(i18n.language(), 'ar')
                again.start('language', {'code': ''})
                self.assertEqual((i18n.language(), 'language' in store.load()), ('de', False))
                again.close()
            finally:
                service.close()

    def test_the_pages_get_their_catalogue_and_translated_names(self):
        with tempfile.TemporaryDirectory() as folder:
            service = Service(Store(folder))
            server = Server(service, 0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                service.follow_system(['de'])
                def get(path, token=server.token):
                    connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    connection.request('GET', path, headers={'Authorization': 'Bearer ' + token})
                    response = connection.getresponse()
                    body = response.read()
                    connection.close()
                    return response.status, json.loads(body)
                self.assertEqual(get('/api/i18n', 'wrong')[0], 401)
                status, answer = get('/api/i18n')
                self.assertEqual((status, answer['language'], answer['catalogue']['Stop']), (200, 'de', 'Stopp'))
                controls = get('/api/controls')[1]
                self.assertEqual(dict(controls['pad_actions'])[''], 'Nichts')
                # Identifiers never change with the language.
                self.assertEqual(controls['pad_buttons'][0][0], 'south')
                self.assertEqual(controls['actions'][0][0], 'up')
            finally:
                server.shutdown(); server.server_close(); thread.join(); service.close()


class SourceTests(unittest.TestCase):
    """Every message the interface can show goes through the catalogue."""

    def test_messages_are_made_with_tr(self):
        bare = []
        for path in sorted((APP / 'orbit_play').glob('*.py')):
            def literal(node):
                if isinstance(node, ast.Constant):
                    return isinstance(node.value, str) and bool(node.value.strip())
                if isinstance(node, ast.JoinedStr):
                    return True
                if isinstance(node, ast.BinOp):
                    return literal(node.left) or literal(node.right)
                if isinstance(node, ast.IfExp):
                    return literal(node.body) or literal(node.orelse)
                return False
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                found = []
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id == 'FlowError' and len(node.args) == 2:
                        found.append(node.args[1])
                    found += [keyword.value for keyword in node.keywords if keyword.arg == 'message']
                elif (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Subscript)
                      and isinstance(node.targets[0].slice, ast.Constant) and node.targets[0].slice.value == 'message'):
                    found.append(node.value)
                bare += [f'{path.name}:{node.lineno}' for value in found if literal(value)]
        self.assertEqual(bare, [])

    def test_the_english_catalogue_is_up_to_date_and_the_others_fit_it(self):
        script = APP.parent / 'tools/i18n.py'
        i18n_dir = APP / 'i18n' if (APP / 'i18n').is_dir() else APP.parent / 'i18n'
        if script.is_file():
            result = subprocess.run([sys.executable, str(script), '--check'], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr[:2000])
        english = json.loads((i18n_dir / 'en.json').read_text(encoding='utf-8'))
        for phrase in ('Stream ended. Ready when you are.', 'Start playing', 'PS5 profile: {user}', 'Trust your computer',
                       'Works once, for {minutes} minutes.', 'Mic on', 'Same as this computer', 'Nothing', 'Cross'):
            self.assertIn(phrase, english)
        # The product's name and sample values are never phrases.
        for phrase in ('Orbit Play', 'PS5_IP', '000000', '720p'):
            self.assertNotIn(phrase, english)

    def test_every_listed_language_has_a_catalogue_once_translated(self):
        i18n_dir = APP / 'i18n' if (APP / 'i18n').is_dir() else APP.parent / 'i18n'
        present = {path.stem for path in i18n_dir.glob('*.json')}
        self.assertLessEqual(present, set(i18n.CODES))
        # The page marks its phrases; the script translates through t() and the language list is on the page.
        page = (APP / 'web/index.html').read_text(encoding='utf-8')
        script = (APP / 'web/app.js').read_text(encoding='utf-8')
        self.assertGreater(page.count('data-i18n'), 100)
        self.assertIn('id="language"', page)
        self.assertIn('function translatePage()', script)
        self.assertIn("api('i18n')", script)


if __name__ == '__main__':
    unittest.main()
