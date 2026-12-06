#    test_translation.py
#        A test suite for the translation mechanism
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2026 Scrutiny Debugger

from test.gui.base_gui_test import ScrutinyBaseGuiTest
from scrutiny.gui.lang.translator import tr, set_lang, Translator
from scrutiny.gui.lang.lang_code import LangCode
from scrutiny.tools.typing import *


class TestLocalServerRunner(ScrutinyBaseGuiTest):
    def test_translate(self):
        set_lang(LangCode.English)
        self.assertEqual(tr('Dashboard'), 'Dashboard')
        set_lang(LangCode.French)
        self.assertEqual(tr('Dashboard'), 'Tableau de bord')

    def test_all_languages(self):
        translator = Translator('test')
        for lang in LangCode:
            translator.set_language(lang)
            self.assertEqual(translator.get_language(), lang)

    def test_no_missing_keys(self):
        translator = Translator('test')
        previous_mapping: Optional[Dict[str, str]] = None
        for lang in LangCode:
            translator.set_language(lang)
            self.assertEqual(translator.get_language(), lang)
            mapping = translator.get_active_mapping()
            if previous_mapping is None:
                previous_mapping = mapping
            else:
                self.assertCountEqual(mapping.keys(), previous_mapping.keys(), f"lang={lang}")

    def test_no_empty_string(self):
        translator = Translator('test')
        for lang in LangCode:
            translator.set_language(lang)
            self.assertEqual(translator.get_language(), lang)
            mapping = translator.get_active_mapping()
            for val in mapping.values():
                self.assertNotEqual(val, "")
