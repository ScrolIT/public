"""Turns feed HTML or an article page into plain text."""

import html as html_lib
import re

import lxml.html
import trafilatura

# A feed body at least this long is taken as the full article. Shorter ones
# are teasers, so the article page is fetched instead; a teaser is never sent
# on its own, even when the page cannot be fetched.
MIN_FEED_CHARS = 1500
# Anything shorter is a teaser or an error page, not an article worth summarizing.
MIN_ARTICLE_CHARS = 500

# Medium appends this to every feed item.
_MEDIUM_FOOTER = re.compile(r"\n*[^\n]*was originally published in [^\n]* on Medium, where people are continuing the conversation[^\n]*$")

_BLOCK_TAGS = {
    "p", "div", "section", "article", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
    "pre", "blockquote", "table", "tr", "figure", "figcaption", "hr", "dl", "dt", "dd",
}
_DROP_TAGS = ["script", "style", "noscript", "iframe", "svg", "img", "video", "audio", "form"]


def html_to_text(html: str) -> str:
    """Plain text from an HTML fragment, one blank line between blocks."""
    if not html or not html.strip():
        return ""
    if "<" not in html:
        return _tidy(html_lib.unescape(html))
    # Without its own parser, lxml uses one global parser, and the worker threads
    # then share a libxml2 string dictionary that has no lock. Growing it from
    # two threads at once corrupts the heap and kills the process (#45).
    root = lxml.html.fragment_fromstring(html, create_parent="div", parser=lxml.html.HTMLParser())
    for el in root.iter(*_DROP_TAGS):
        el.drop_tree()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag == "br":
            el.tail = "\n" + (el.tail or "")
        elif el.tag in _BLOCK_TAGS:
            el.text = "\n\n" + (el.text or "")
            el.tail = "\n\n" + (el.tail or "")
    return _tidy(root.text_content())


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def extract_article(html: bytes | str, url: str) -> str:
    text = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        favor_recall=True,
        deduplicate=True,
    )
    return _tidy(text or "")


def feed_body(entry) -> str:
    """The longest text a feedparser entry carries (content:encoded, content, summary)."""
    candidates = [c.get("value", "") for c in entry.get("content", [])]
    candidates.append(entry.get("summary", ""))
    texts = [_MEDIUM_FOOTER.sub("", html_to_text(c)) for c in candidates]
    return max(texts, key=len, default="")
