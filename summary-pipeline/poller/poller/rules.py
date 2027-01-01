"""Compare the quantities and Latin-script terms in key points with one article."""

import re
from dataclasses import dataclass
from decimal import Decimal

# Store powers of ten, so even a long decimal needs no rounding when scaled.
SCALE = {
    "k": 3, "thousand": 3, "천": 3, "만": 4,
    "십만": 5, "백만": 6, "천만": 7, "십억": 9, "백억": 10, "천억": 11,
    "m": 6, "million": 6, "억": 8, "b": 9, "billion": 9,
    "t": 12, "trillion": 12, "조": 12,
}
UNIT_NAMES = {
    "USD": ("$", "USD", "dollar", "dollars", "달러"),
    "KRW": ("₩", "KRW", "won", "원"),
    "percent": ("%", "percent", "퍼센트"),
    "percentage point": ("percentage point", "percentage points", "%포인트", "%p", "퍼센트포인트"),
    "parameter": ("parameter", "parameters", "파라미터"),
    "inch": ("inch", "inches", "인치"),
    "minute": ("minute", "minutes", "분"),
    "second": ("second", "seconds", "초"),
    "hour": ("hour", "hours", "시간"),
    "year": ("year", "years", "년"),
    "times": ("x", "times", "배"),
}
UNITS = {name.casefold(): unit for unit, names in UNIT_NAMES.items() for name in names}
# Bit and byte symbols differ by case (Gb vs GB).
UNIT_SYMBOLS = (
    "KiB", "MiB", "GiB", "TiB", "KB", "MB", "GB", "TB", "Kb", "Mb", "Gb", "Tb",
    "kg", "mg", "km", "cm", "mm", "ms", "GHz", "MHz", "kHz", "Hz", "kW", "kWh",
)


def alternatives(words):
    return "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))


# Consume each span once. In particular, do not extract 4 from NVFP4 or
# re-read the M in $27M as a name. A Korean particle may follow any span.
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
DOTTED_VERSION = r"[0-9]+(?:\.[0-9]+){2,}(?:[-+][a-z0-9.-]*[a-z0-9])?"
NAME = r"(?<!_)_*[a-z0-9]+(?:[./-][a-z0-9]+|_+[a-z0-9]+)*_*(?:\+\+|#)?"
# Bound Korean units on word or particle boundaries so 원문 and 배포 do not
# trigger currency or multiplier checks. Quantities already consume their unit.
KOREAN_UNITS = [name for name in UNITS if not name.isascii() and name != "시간"]
PARTICLE = r"(?:으로|에서|까지|부터|처럼|마다|단위|당|은|는|이|가|을|를|의|에|로|와|과|도|만)*"
STANDALONE_UNIT = (
    rf"(?<![가-힣])(?:{alternatives(KOREAN_UNITS)})(?={PARTICLE}(?![가-힣]))"
    rf"|(?<![가-힣])시간(?=당|[ ]*단위)|percentage[ ]points?(?![a-z])|%포인트|%p|[%$₩]"
)
# Common written counts in Korean key points, such as "다섯 가지" and "수천 건".
# Requiring a counter avoids treating 세 in 세대 or 한 in 한국 as a quantity.
WRITTEN_COUNT = (
    r"(?<![가-힣])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|수십|수백|수천|수만)"
    rf"[ ]*(?:가지|건|개|명|번|배|년|시간|분|초)(?={PARTICLE}(?![가-힣]))"
)
QUANTITY = (
    rf"(?P<sign>(?<![0-9])[+−-])?"
    rf"(?:(?P<prefix>[$₩]|USD|KRW)[ \t]*)?"
    rf"(?P<number>{NUMBER})"
    rf"(?:[ \t-]*(?P<scale>{alternatives(SCALE)})(?![a-z]))?"
    rf"(?:[ \t-]*(?:(?P<unit>{alternatives(UNITS)})|"
    rf"(?P<symbol>(?-i:{alternatives(UNIT_SYMBOLS)})))(?![a-z0-9]))?"
)
TOKEN = re.compile(
    rf"(?P<version>{DOTTED_VERSION})(?![a-z0-9])|"
    rf"{QUANTITY}(?![a-z0-9]|\.[0-9])|(?P<count>{WRITTEN_COUNT})|{STANDALONE_UNIT}|(?P<name>{NAME})",
    re.ASCII | re.IGNORECASE,
)


def terms(text, *, source=False):
    """Yield spelling, comparison key and whether its use needs context."""
    previous = None
    for match in TOKEN.finditer(text):
        spelling = match[0]
        if match["count"]:
            yield spelling, spelling.replace(" ", ""), True
        elif match["number"] is None:
            name = spelling.casefold()
            unit = spelling if spelling in UNIT_SYMBOLS else UNITS.get(name)
            if unit:
                yield spelling, ("unit", unit), True
            else:
                # Digits and identifier punctuation distinguish HTTP/2, C++,
                # timeline-scope, etc. A quoted or camel-case name can be an
                # identifier even without digits.
                quoted = match.start() > 0 and text[match.start() - 1] == "`" and text.startswith("`", match.end())
                camel_case = re.search(r"[a-z][A-Z][a-z]", spelling)
                identifier = not spelling.isalpha() or bool(camel_case) or quoted or text.startswith("()", match.end())
                yield spelling, name, identifier
        else:
            number = match["number"].replace(",", "")
            scale = SCALE.get((match["scale"] or "").casefold(), 0)
            unit = match["symbol"] or UNITS.get((match["unit"] or "").casefold())
            currency = UNITS.get((match["prefix"] or "").casefold())
            sign = "-" if match["sign"] in ("-", "−") else ""
            value = Decimal(f"{sign}{number}e{scale}")
            # An unprefixed two-part version looks like a decimal. Keep its
            # exact spelling available in the source; Python 3.10 != Python 3.1.
            bare_decimal = "." in number and not (match["sign"] or scale or unit or currency)
            product_version = (
                bare_decimal and previous is not None and previous["name"]
                and text[previous.end():match.start()].isspace()
            )
            if source or not product_version:
                yield spelling, (value, currency or unit), True
            if bare_decimal and (source or product_version):
                yield spelling, number, True
            if source and (currency or unit):
                yield spelling, ("unit", currency or unit), True
        previous = match


@dataclass
class RuleResult:
    context_terms: list[str]
    unseen: list[str]

    @property
    def suspect(self):
        return bool(self.context_terms or self.unseen)


class ArticleRules:
    """Index the title and body once for all three key points."""

    def __init__(self, title, body):
        self.source_terms = {
            key for text in (title, body) for _, key, _ in terms(text, source=True)
        }

    def check(self, point):
        context_terms = []
        unseen = []
        for spelling, key, needs_context in terms(point):
            if needs_context and spelling not in context_terms:
                context_terms.append(spelling)
            if key not in self.source_terms and spelling not in unseen:
                unseen.append(spelling)
        return RuleResult(context_terms, unseen)
