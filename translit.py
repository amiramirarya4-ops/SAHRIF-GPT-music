"""
High-accuracy Persian → Finglish transliteration for search.

Design goals:
- Deterministic and readable output suited for music search (Spotify/YouTube)
- Robust normalization for Arabic↔Persian variants and diacritics
- Contextual rules for و (v/o/u/w), ی (y/i), and final ه → e
- No external dependencies; pure Python with explicit Unicode codepoints
"""
from __future__ import annotations

import re
from dataclasses import dataclass


# Diacritics, tatweel, control marks
_STRIP_RE = re.compile(r"[\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200C\u200D\u200F\u0610-\u061A]")

# Normalize Arabic forms to Persian baseline and tidy hamza forms
_NORM_MAP = {
    "\u064a": "\u06cc",  # ي → ی
    "\u0643": "\u06a9",  # ك → ک
    "\u0629": "\u0647",  # ة → ه
    "\u06c0": "\u0647",  # ۀ → ه (approximate)
    "\u0622": "\u0627",  # آ → ا (drop maddah)
    "\u0623": "\u0627",  # أ → ا
    "\u0625": "\u0627",  # إ → ا
    "\u0624": "\u0648",  # ؤ → و
    "\u0626": "\u06cc",  # ئ → ی
    # Visible ZWNJ replacement (to keep morpheme boundary optionally)
    "\u200c": "\u200c",
}

# Arabic-Indic and Persian digits to Latin
_DIGITS = {
    "\u0660": "0", "\u0661": "1", "\u0662": "2", "\u0663": "3", "\u0664": "4",
    "\u0665": "5", "\u0666": "6", "\u0667": "7", "\u0668": "8", "\u0669": "9",
    "\u06f0": "0", "\u06f1": "1", "\u06f2": "2", "\u06f3": "3", "\u06f4": "4",
    "\u06f5": "5", "\u06f6": "6", "\u06f7": "7", "\u06f8": "8", "\u06f9": "9",
}


@dataclass
class Options:
    q_for_qaf: bool = False       # ق → q (else gh)
    keep_ayn: bool = False        # ع kept as ' (else drop)
    zwnj_as_hyphen: bool = True   # ZWNJ shown as '-'
    final_he_as_e: bool = True    # Final ه → e when not preceded by a vowel


class PersianTransliterator:
    def __init__(self, opts: Options | None = None):
        self.opts = opts or Options()
        self.map = {
            "\u0627": "a",  # ا
            "\u0628": "b",  # ب
            "\u067e": "p",  # پ
            "\u062a": "t",  # ت
            "\u062b": "s",  # ث
            "\u062c": "j",  # ج
            "\u0686": "ch", # چ
            "\u062d": "h",  # ح
            "\u062e": "kh", # خ
            "\u062f": "d",  # د
            "\u0630": "z",  # ذ
            "\u0631": "r",  # ر
            "\u0632": "z",  # ز
            "\u0698": "zh", # ژ
            "\u0633": "s",  # س
            "\u0634": "sh", # ش
            "\u0635": "s",  # ص
            "\u0636": "z",  # ض
            "\u0637": "t",  # ط
            "\u0638": "z",  # ظ
            "\u063a": "gh", # غ
            "\u0641": "f",  # ف
            "\u0642": ("q" if self.opts.q_for_qaf else "gh"), # ق
            "\u06a9": "k",  # ک
            "\u06af": "g",  # گ
            "\u0644": "l",  # ل
            "\u0645": "m",  # م
            "\u0646": "n",  # ن
            "\u0647": "h",  # ه (contextual at final)
            # و, ی handled contextually
        }

    @staticmethod
    def _normalize(text: str) -> str:
        if not text:
            return ""
        # Map variants
        for a, b in _NORM_MAP.items():
            text = text.replace(a, b)
        # Strip diacritics/tatweel/marks
        text = _STRIP_RE.sub("", text)
        # Convert digits
        for a, b in _DIGITS.items():
            text = text.replace(a, b)
        return text

    @staticmethod
    def _is_persian_letter(ch: str) -> bool:
        return "\u0600" <= ch <= "\u06FF"

    def transliterate_word(self, word: str) -> str:
        # ZWNJ handling
        if self.opts.zwnj_as_hyphen:
            word = word.replace("\u200c", "-")
        else:
            word = word.replace("\u200c", " ")

        out: list[str] = []
        n = len(word)
        vowels = set("aeiou")
        for i, ch in enumerate(word):
            nxt = word[i+1] if i+1 < n else ""

            # ع (ayn)
            if ch == "\u0639":
                if self.opts.keep_ayn:
                    out.append("'")
                continue

            # ی: start → y, elsewhere → i
            if ch == "\u06cc":
                out.append("y" if i == 0 else "i")
                continue

            # و: start → v, else vowel o/u with a small heuristic
            if ch == "\u0648":
                if i == 0:
                    out.append("v")
                else:
                    # If next is ی (forming 'وی' ≈ 'ui'), prefer 'u'
                    if nxt == "\u06cc":
                        out.append("u")
                    # Default to 'o'; allow 'u' when explicitly followed by و again (وو)
                    else:
                        out.append("u" if nxt == "\u0648" else "o")
                continue

            # Final ه → e when not after a vowel; else keep 'h'
            if ch == "\u0647" and i == n - 1 and self.opts.final_he_as_e:
                if not out or (out[-1][-1] not in vowels):
                    out.append("e")
                    continue

            mapped = self.map.get(ch)
            if mapped is not None:
                out.append(mapped)
                continue

            # Keep Latin/punct/digits as-is
            out.append(ch)
        return "".join(out)

    def transliterate(self, text: str) -> str:
        text = self._normalize(text)
        if not text:
            return ""
        # Split on whitespace, then further split on punctuation but keep them
        parts = re.split(r"(\s+)", text)
        res: list[str] = []
        for part in parts:
            if not part:
                continue
            if part.isspace():
                res.append(part)
                continue
            tokens = re.split(r"([-,.;:!?()\[\]{}\"'|/\\])", part)
            for tok in tokens:
                if not tok:
                    continue
                if any(self._is_persian_letter(c) for c in tok):
                    res.append(self.transliterate_word(tok))
                else:
                    res.append(tok)
        # Normalize spaces and lowercase for stable search
        return re.sub(r"\s+", " ", "".join(res)).strip().lower()


def persian_to_finglish(text: str, **kwargs) -> str:
    return PersianTransliterator(Options(**kwargs)).transliterate(text)

