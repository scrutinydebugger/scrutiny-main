#    translator.py
#        The translation engine. Loads language mappings and provides the tr() function used
#        across the GUI
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2026 Scrutiny Debugger

__all__ = ['tr', 'Translator', 'LangCode', 'Language', 'save_lang_preference', 'translate_with_lang']

import logging
import os
import re
import sys
from dataclasses import dataclass

from scrutiny.tools.typing import *
from scrutiny.gui.lang.lang_code import LangCode
from scrutiny.gui.core.persistent_data import gui_persistent_data
from scrutiny.gui.lang.mappings import en, fr, de, es, hi, it, ja, ko, pl, pt_BR, ru, zh_CN, zh_TW


DEFAULT_LANG = LangCode.English

_MAPPING_MODULES: Dict[LangCode, Dict[str, str]] = {
    LangCode.English: en.MAPPING,
    LangCode.French: fr.MAPPING,
    LangCode.German: de.MAPPING,
    LangCode.Spanish: es.MAPPING,
    LangCode.Hindi: hi.MAPPING,
    LangCode.Italian: it.MAPPING,
    LangCode.Japanese: ja.MAPPING,
    LangCode.Korean: ko.MAPPING,
    LangCode.Polish: pl.MAPPING,
    LangCode.PortugueseBrazil: pt_BR.MAPPING,
    LangCode.Russian: ru.MAPPING,
    LangCode.ChineseSimplified: zh_CN.MAPPING,
    LangCode.ChineseTraditional: zh_TW.MAPPING,
}

# Locales that need a full match (language + region) because multiple LangCode entries share the same language prefix
_FULL_LOCALE_MAP: Dict[str, LangCode] = {
    'zh_cn': LangCode.ChineseSimplified,
    'zh_tw': LangCode.ChineseTraditional,
    'zh_hans': LangCode.ChineseSimplified,   # macOS BCP 47 script subtag
    'zh_hant': LangCode.ChineseTraditional,  # macOS BCP 47 script subtag
    'pt_br': LangCode.PortugueseBrazil,
}

# Locales that can be matched by the 2-letter language prefix alone
_PREFIX_MAP: Dict[str, LangCode] = {
    'en': LangCode.English,
    'fr': LangCode.French,
    'hi': LangCode.Hindi,
    'de': LangCode.German,
    'es': LangCode.Spanish,
    'ja': LangCode.Japanese,
    'ko': LangCode.Korean,
    'ru': LangCode.Russian,
    'it': LangCode.Italian,
    'pl': LangCode.Polish,
}


@dataclass
class Language:
    code: LangCode
    name: str


class Translator:
    PERSISTENT_DATA_KEY = 'lang'

    AVAILABLE_LANGUAGES = {
        LangCode.English: Language(LangCode.English, "English"),
        LangCode.French: Language(LangCode.French, "Français"),
        LangCode.ChineseSimplified: Language(LangCode.ChineseSimplified, "简体中文"),
        LangCode.ChineseTraditional: Language(LangCode.ChineseTraditional, "繁體中文"),
        LangCode.Hindi: Language(LangCode.Hindi, "हिन्दी"),
        LangCode.German: Language(LangCode.German, "Deutsch"),
        LangCode.Spanish: Language(LangCode.Spanish, "Español"),
        LangCode.Japanese: Language(LangCode.Japanese, "日本語"),
        LangCode.Korean: Language(LangCode.Korean, "한국어"),
        LangCode.PortugueseBrazil: Language(LangCode.PortugueseBrazil, "Português (Brasil)"),
        LangCode.Russian: Language(LangCode.Russian, "Русский"),
        LangCode.Italian: Language(LangCode.Italian, "Italiano"),
        LangCode.Polish: Language(LangCode.Polish, "Polski"),
    }

    _logger: logging.Logger
    _lang_mapping: Dict[str, str]
    _current_lang: LangCode

    def __init__(self, lang: LangCode = DEFAULT_LANG) -> None:
        self._logger = logging.getLogger(self.__class__.__name__)
        self._lang_mapping = {}
        self._current_lang = DEFAULT_LANG
        self.set_language(lang)

    @staticmethod
    def _load_mapping(lang_code: LangCode) -> Optional[Dict[str, str]]:
        return _MAPPING_MODULES.get(lang_code)

    @classmethod
    def get_available_languages(cls) -> Dict[LangCode, Language]:
        return cls.AVAILABLE_LANGUAGES.copy()

    def get_language(self) -> LangCode:
        return self._current_lang

    def set_language(self, lang_code: LangCode) -> bool:
        if lang_code not in self.AVAILABLE_LANGUAGES:
            self._logger.error(f"Unknown language code '{lang_code}', falling back to English")
            lang_code = DEFAULT_LANG
        self._current_lang = lang_code
        mapping = self._load_mapping(lang_code)
        if mapping is None:
            self._logger.error(f"No translation mapping available for {lang_code}")
            self._lang_mapping = {}
            return False
        self._lang_mapping = mapping
        return True

    def translate(self, s: str) -> str:
        translated = self._lang_mapping.get(s, None)
        if translated is None:
            if self._logger.isEnabledFor(logging.DEBUG):
                self._logger.warning(f"Missing translation for key='{s}' in language '{self._current_lang.value}'")
            return s
        return translated

    def translate_with_lang(self, lang_code: LangCode, key: str) -> str:
        """Translate a key using a specific language mapping without changing the current language"""
        mapping = self._load_mapping(lang_code)
        if mapping is None:
            return key
        return mapping.get(key, key)

    def get_active_mapping(self) -> Dict[str, str]:
        return self._lang_mapping.copy()

    @staticmethod
    def get_system_lang() -> Optional[LangCode]:
        system_lang_str: Optional[str] = None
        try:
            if sys.platform == 'win32':
                import ctypes
                import locale
                lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
                system_lang_str = locale.windows_locale.get(lcid)
            elif sys.platform == 'darwin':
                import subprocess
                result = subprocess.run(['defaults', 'read', '-g', 'AppleLanguages'], capture_output=True, text=True)
                if result.returncode == 0:
                    match = re.search(r'[a-zA-Z]{2,}(?:[-_][a-zA-Z]+)*', result.stdout)
                    if match:
                        system_lang_str = match.group(0)
            else:
                # GNU gettext resolution order for UI language
                for var in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
                    val = os.environ.get(var, '')
                    if var == 'LANGUAGE':
                        val = val.split(':')[0]
                    if val:
                        system_lang_str = val.split('.')[0]
                        break
        except Exception:
            pass

        if system_lang_str is None:
            return None

        system_lang_str = system_lang_str.replace('-', '_').lower()
        lang_code = _FULL_LOCALE_MAP.get(system_lang_str)
        if lang_code is not None:
            return lang_code

        prefix = system_lang_str[:2]
        return _PREFIX_MAP.get(prefix)


def _select_language() -> LangCode:
    try:
        stored = gui_persistent_data.global_namespace().get(Translator.PERSISTENT_DATA_KEY)
        if isinstance(stored, str):
            return LangCode(stored)
    except Exception:
        pass

    system_lang = Translator.get_system_lang()
    if system_lang is not None:
        return system_lang
    return DEFAULT_LANG


global_translator = Translator(_select_language())


def tr(key: str) -> str:
    return global_translator.translate(key)


def set_lang(lang: LangCode) -> None:
    global_translator.set_language(lang)


def save_lang_preference(lang: LangCode) -> None:
    gui_persistent_data.global_namespace().set_str(Translator.PERSISTENT_DATA_KEY, lang.value)


def translate_with_lang(lang: LangCode, key: str) -> str:
    return global_translator.translate_with_lang(lang, key)
