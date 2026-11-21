"""Which words are ordinary English and which are well-known names (caption accuracy, proof list).

The system word list (`/usr/share/dict/words`, 236k entries on macOS) gives both: its lowercase entries are common
words, its capitalised entries are known proper nouns (Harvard, Columbia, Franklin, British…). A small built-in list
covers function words when the file is missing, and acronyms the list lacks (AI, FBI, GDP…). Lookups strip
possessives and plural endings, so "oranges" and "Alzheimer's" are found by their base word.

Used to stop on-screen text from rewriting ordinary speech ("you" → "YOU'D") and to keep everyday words and
well-known names out of the owner's proof list.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

WORDS_FILE = Path(os.environ.get("REEL_WORDS_FILE", "/usr/share/dict/words"))

FUNCTION_WORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being below between both but by
can could did do does doing done down during each either even ever every few for from further get got had has have having he
her here hers herself him himself his how however i if in into is it its itself just let like made make many may me might
more most much must my myself never new no nor not now of off often on once one only or other our ours ourselves out over own
people really right said same say see she should since so some still such take than that the their theirs them themselves then
there these they thing things think this those though through time to too two under until up upon us use used very want was
we well were what when where whether which while who whom whose why will with without would yes yet you your yours yourself
yourselves day way man men woman women world life year years human humans good great little long first last old big high
small large next early young important public bad able know go going come came went look looking give gave tell told work
call try ask need feel become leave put mean keep begin seem help talk turn start show hear play run move live believe hold
bring happen write provide sit stand lose pay meet include continue set learn change lead understand watch follow stop
create speak read allow add spend grow open walk win offer remember love consider appear buy wait serve die send expect build
stay fall cut reach kill remain suggest raise pass sell require report decide pull
""".split())

# everyday words newer than the system word list (it predates them)
MODERN_WORDS = frozenset("""
podcast podcasts internet online offline website websites app apps smartphone email emails startup startups influencer
influencers vlog vlogger blog blogger reel reels hashtag hashtags selfie livestream streaming download upload login
""".split())

TITLES = frozenset({"Dr", "Mr", "Mrs", "Ms", "Prof", "Sr", "Jr", "St", "Sir", "Madam", "Shri", "Smt", "Ji"})

ACRONYMS = frozenset("""
AI AGI API APR ATM B2B B2C BBC CBI CCTV CEO CFO CIA CMO COO CPU CTO CNN COVID DIY DNA DSLR EMI EPF ETF EU EV FBI FD FDI FIR GDP MD MP MLA
GPU GST HDFC HIV HR IAS ICICI IIM IIT IMF IPL IPO ISRO IT KPI LIC LLM MBA ML MRI NASA NATO NBA NEET NFL NFT NGO NRI NSE BSE
OCD PAN PDF PhD PM PPF PR PTSD RBI ROI RNA SaaS SBI SEBI SEO SIP SUV TV UAE UK UN UPI UPSC US USA VPN WHO WiFi
""".split())

_SUFFIXES = ("'s", "’s", "s'", "es", "s")


@lru_cache(maxsize=1)
def _dictionary() -> tuple[frozenset[str], frozenset[str]]:
    """(common lowercase words, known capitalised names) from the system word list; empty sets when it is missing."""
    try:
        lines = WORDS_FILE.read_text(encoding="utf-8", errors="ignore").split()
    except OSError:
        return frozenset(), frozenset()
    common = frozenset(w for w in lines if w[:1].islower())
    names = frozenset(w for w in lines if w[:1].isupper())
    return common, names


def _bare(word: str) -> str:
    return re.sub(r"^[^\w]+|[^\w']+$", "", word.strip())


def _bases(word: str) -> list[str]:
    """The word and its forms without a possessive or plural ending ("oranges" → orange, "Alzheimer's" → Alzheimer)."""
    out = [word]
    for suf in _SUFFIXES:
        if len(word) > len(suf) + 2 and word.lower().endswith(suf):
            out.append(word[: -len(suf)])
    return out


def is_common(word: str) -> bool:
    """An ordinary English word in any capitalisation ("you", "THE", "When", "oranges")."""
    common, _ = _dictionary()
    w = _bare(word)
    if not w:
        return False
    head = re.split(r"['’]", w)[0]  # a contraction is as ordinary as its base word: YOU'D, they're, don't
    forms = _bases(w) + ([head] if head and head != w else [])
    return any(b.lower() in FUNCTION_WORDS or b.lower() in MODERN_WORDS or b.lower() in common for b in forms)


def is_known_name(word: str) -> bool:
    """A proper noun or acronym the word list or the built-in acronym list knows (Harvard, Chinese, FBI, AI)."""
    _, names = _dictionary()
    w = _bare(word)
    if not w:
        return False
    return any(b in ACRONYMS or b.upper() in ACRONYMS or b in TITLES or b in names or b.capitalize() in names for b in _bases(w))
