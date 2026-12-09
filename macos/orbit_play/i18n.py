"""The interface language. The English text is the key, as in Orbit Store: a phrase
without a translation shows in English. Catalogues are i18n/<code>.json, shared by
the app's pages, its messages, the player and the PS5 helper's pages.

    tr('Stream ended. Ready when you are.')
    tr('App {app}; running PS5 helper {helper}.', app=..., helper=...)
    N_('Cross')    # marks a phrase that is translated where it is shown
"""
import json
import locale
import os
import threading

from .runtime import ROOT

# Each language under its own name, in the order the interface lists them.
LANGUAGES = (
    ('en', 'English'), ('id', 'Bahasa Indonesia'), ('cs', 'Čeština'), ('da', 'Dansk'), ('de', 'Deutsch'),
    ('es', 'Español'), ('fr', 'Français'), ('it', 'Italiano'), ('hu', 'Magyar'), ('nl', 'Nederlands'),
    ('nb', 'Norsk bokmål'), ('pl', 'Polski'), ('pt-BR', 'Português (Brasil)'), ('pt-PT', 'Português (Portugal)'),
    ('ro', 'Română'), ('fi', 'Suomi'), ('sv', 'Svenska'), ('tr', 'Türkçe'), ('el', 'Ελληνικά'), ('ru', 'Русский'),
    ('uk', 'Українська'), ('ar', 'العربية'), ('ja', '日本語'), ('ko', '한국어'), ('zh-Hans', '简体中文'),
    ('zh-Hant', '繁體中文'),
)
CODES = tuple(code for code, _ in LANGUAGES)
RIGHT_TO_LEFT = ('ar',)

_lock = threading.Lock()
_current, _table = 'en', {}


def N_(text):
    """Marks a phrase for the catalogues; it is translated where it is shown."""
    return text


def match(tag):
    """The closest language for a system or browser tag: de-AT is German, Portuguese is
    Brazilian unless it names another country, Chinese is Traditional for Taiwan, Hong Kong
    and Macau, and any Norwegian is Bokmål. None when there is no catalogue for it."""
    if not isinstance(tag, str):
        return None
    parts = tag.lower().replace('_', '-').split('.')[0].split('-')
    base = parts[0]
    if base == 'pt':
        return 'pt-BR' if len(parts) == 1 or 'br' in parts else 'pt-PT'
    if base == 'zh':
        return 'zh-Hant' if any(part in ('hant', 'tw', 'hk', 'mo') for part in parts) else 'zh-Hans'
    if base in ('no', 'nn'):
        return 'nb'
    return base if base in CODES else None


def system_language(tags=None):
    """The first of the computer's preferred languages that has a catalogue; English otherwise.
    `tags` come from the window system when there is one; without them the environment's locale."""
    if tags is None:
        tags = [os.environ.get(name, '') for name in ('LC_ALL', 'LC_MESSAGES', 'LANG')]
        try:
            tags.append(locale.getlocale()[0] or '')
        except ValueError:
            pass
    return next((code for code in map(match, tags) if code), 'en')


def folder():
    bundled = ROOT / 'i18n'
    return bundled if bundled.is_dir() else ROOT.parent / 'i18n'


def catalogue(code):
    """A language's phrases, or none for English and for a file that is missing or broken."""
    if code == 'en' or code not in CODES:
        return {}
    try:
        table = json.loads((folder() / f'{code}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {key: value for key, value in table.items() if isinstance(value, str)} if isinstance(table, dict) else {}


def set_language(code):
    global _current, _table
    code = code if code in CODES else 'en'
    table = catalogue(code)
    with _lock:
        _current, _table = code, table
    return code


def language():
    return _current


def right_to_left(code=None):
    return (code or _current) in RIGHT_TO_LEFT


def tr(text, **values):
    """The phrase in the interface language, with its {names} filled in."""
    phrase = _table.get(text, text)
    if not values:
        return phrase
    try:
        return phrase.format(**values)
    except (KeyError, IndexError, ValueError):
        # A translation with a broken placeholder must never hide the message.
        return text.format(**values)
