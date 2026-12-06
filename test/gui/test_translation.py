#    test_translation.py
#        A test suite for the translation mechanism
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2026 Scrutiny Debugger

import ast
import os

from test.gui.base_gui_test import ScrutinyBaseGuiTest
from scrutiny.gui.lang.translator import tr, set_lang, Translator
from scrutiny.gui.lang.lang_code import LangCode
from scrutiny.tools.typing import *


class TestTranslation(ScrutinyBaseGuiTest):
    def test_translate(self):
        set_lang(LangCode.English)
        self.assertEqual(tr('Dashboard'), 'Dashboard')
        set_lang(LangCode.French)
        self.assertEqual(tr('Dashboard'), 'Tableau de bord')

    def test_all_languages(self):
        translator = Translator()
        for lang in LangCode:
            translator.set_language(lang)
            self.assertEqual(translator.get_language(), lang)

    def test_no_missing_keys(self):
        translator = Translator()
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
        translator = Translator()
        for lang in LangCode:
            translator.set_language(lang)
            self.assertEqual(translator.get_language(), lang)
            mapping = translator.get_active_mapping()
            for val in mapping.values():
                self.assertNotEqual(val, "")

    def test_all_tr_literals_have_mapping(self):
        # Scan all .py files under scrutiny/gui/ for tr() calls with string literals
        # and verify each literal exists in every language mapping
        import scrutiny.gui
        gui_root = os.path.dirname(scrutiny.gui.__file__)

        tr_literals: Set[str] = set()
        for dirpath, _dirnames, filenames in os.walk(gui_root):
            for filename in filenames:
                if not filename.endswith('.py'):
                    continue
                filepath = os.path.join(dirpath, filename)
                with open(filepath, 'r', encoding='utf-8') as f:
                    try:
                        tree = ast.parse(f.read(), filename=filepath)
                    except SyntaxError:
                        continue

                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    func = node.func
                    is_tr = isinstance(func, ast.Name) and func.id == 'tr'
                    if not is_tr:
                        continue
                    if len(node.args) < 1:
                        continue
                    arg = node.args[0]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        tr_literals.add(arg.value)

        self.assertGreater(len(tr_literals), 0, "Should have found at least some tr() calls")

        translator = Translator()
        for lang in LangCode:
            translator.set_language(lang)
            mapping = translator.get_active_mapping()
            missing = tr_literals - set(mapping.keys())
            self.assertEqual(missing, set(), f"lang={lang.value}: missing mapping keys for tr() literals: {missing}")

    def test_read_system_lang(self):
        Translator.get_system_lang()    # Check no exception or deprecation
