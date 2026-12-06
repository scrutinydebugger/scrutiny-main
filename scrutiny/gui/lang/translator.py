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
import importlib
from dataclasses import dataclass

from scrutiny.tools.typing import *
from scrutiny.gui.core.persistent_data import gui_persistent_data, AppPersistentData, GLOBAL_NAMESPACE
from scrutiny.gui.lang.lang_code import LangCode


DEFAULT_LANG = LangCode.English


@dataclass
class Language:
    code: LangCode
    name: str


class Translator:
    PERSISTENT_DATA_KEY = 'lang'

    AVAILABLE_LANGUAGES = {
        LangCode.English: Language(LangCode.English, "English"),
        LangCode.French: Language(LangCode.French, "Fran\u00e7ais"),
        LangCode.Chinese: Language(LangCode.Chinese, "\u7b80\u4f53\u4e2d\u6587"),
        LangCode.ChineseTraditional: Language(LangCode.ChineseTraditional, "\u7e41\u9ad4\u4e2d\u6587"),
        LangCode.Hindi: Language(LangCode.Hindi, "\u0939\u093f\u0928\u094d\u0926\u0940"),
        LangCode.German: Language(LangCode.German, "Deutsch"),
        LangCode.Spanish: Language(LangCode.Spanish, "Espa\u00f1ol"),
        LangCode.Japanese: Language(LangCode.Japanese, "\u65e5\u672c\u8a9e"),
        LangCode.Korean: Language(LangCode.Korean, "\ud55c\uad6d\uc5b4"),
        LangCode.Portuguese: Language(LangCode.Portuguese, "Portugu\u00eas (Brasil)"),
        LangCode.Russian: Language(LangCode.Russian, "\u0420\u0443\u0441\u0441\u043a\u0438\u0439"),
        LangCode.Italian: Language(LangCode.Italian, "Italiano"),
    }

    _logger: logging.Logger
    _lang_mapping: Dict[str, str]
    _current_lang: LangCode
    _storage: AppPersistentData

    def __init__(self, namespace: Optional[str] = None) -> None:
        self._logger = logging.getLogger(self.__class__.__name__)
        self._lang_mapping = {}
        self._current_lang = DEFAULT_LANG
        if namespace is None:
            self._storage = gui_persistent_data.global_namespace()
        else:
            self._storage = gui_persistent_data.get_namespace(namespace)

        try:
            lang = LangCode(self._storage.get_str(self.PERSISTENT_DATA_KEY, DEFAULT_LANG.value))
        except Exception:
            lang = DEFAULT_LANG
        self.set_language(lang)

    @staticmethod
    def _load_mapping(lang_code: LangCode) -> Optional[Dict[str, str]]:
        try:
            module = importlib.import_module(f'.mappings.{lang_code.value}', package=__package__)
        except ImportError:
            return None
        mapping = getattr(module, "MAPPING", None)
        if mapping is None:
            return None
        return cast(Optional[Dict[str, str]], mapping)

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

    def save_language_preference(self, lang_code: LangCode) -> None:
        """Save language preference to persistent data without applying it to the current session"""
        self._storage.set_str(self.PERSISTENT_DATA_KEY, lang_code.value)

    def translate_with_lang(self, lang_code: LangCode, key: str) -> str:
        """Translate a key using a specific language mapping without changing the current language"""
        mapping = self._load_mapping(lang_code)
        if mapping is None:
            return key
        return mapping.get(key, key)

    def get_active_mapping(self) -> Dict[str, str]:
        return self._lang_mapping.copy()


global_translator = Translator()

def tr(key: str) -> str:
    return global_translator.translate(key)


def set_lang(lang: LangCode) -> None:
    global_translator.set_language(lang)


def save_lang_preference(lang: LangCode) -> None:
    global_translator.save_language_preference(lang)


def translate_with_lang(lang: LangCode, key: str) -> str:
    return global_translator.translate_with_lang(lang, key)
