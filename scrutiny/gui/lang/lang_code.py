#    lang_code.py
#        Enum of supported language codes
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2026 Scrutiny Debugger

from enum import Enum


class LangCode(Enum):
    English = 'en'
    French = 'fr'
    ChineseSimplified = 'zh_CN'
    ChineseTraditional = 'zh_TW'
    Hindi = 'hi'
    German = 'de'
    Spanish = 'es'
    Japanese = 'ja'
    Korean = 'ko'
    PortugueseBrazil = 'pt_BR'
    Russian = 'ru'
    Italian = 'it'
    Polish = 'pl'
