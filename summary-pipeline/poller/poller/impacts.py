"""Write one line per user domain on what a summarized article means for it.

Runs after the summary is verified, as a request of its own: the summary
prompt and its verification loop stay as they were evaluated, and an article
whose impacts fail is still published, only without them. The backend stores
each line in card_variant.perspective, which the card detail returns as the
impacts map (docs/erd.md B4).
"""

import json
import logging

import httpx

from .message import IMPACTS_SCHEMA, validate_impacts
from .rules import ArticleRules

log = logging.getLogger("poller")

# Bump whenever IMPACTS_PROMPT or build_impacts_prompt changes.
IMPACTS_PROMPT_VERSION = 1

# The user_domain codes of the backend (V2__domain_tables.sql), in the order
# the prompt describes them.
DOMAINS = ("developer", "it_professional", "student")

IMPACTS_PROMPT = """\
You explain what an IT news article means for three kinds of Korean readers.
You get the article and its verified three-point summary.
Answer only with a JSON object that matches the given schema, one line per
reader, each written for that reader alone:
- developer: software developers. What changes in their code, APIs,
  libraries, tools, infrastructure or security work, and what they should
  check, try or migrate.
- it_professional: non-developer IT workers such as planners, product
  managers, designers, marketers and sales. What changes for their product,
  schedule, cost, customers, competitors or compliance work.
- student: students and job seekers in IT. What to learn or understand from
  it, and what it says about skills, careers or the job market.
For each line:
- Write one or two Korean sentences in the polite 해요 style, at most 150
  characters, ending with a concrete point for that reader.
- The three lines must differ: never reuse a sentence or the same advice.
- Do not repeat the summary. Say why it matters to the reader, not what
  happened.
- Avoid empty phrases that fit any article, such as "주목할 필요가 있어요" or
  "관심을 가져야 해요".
- Use only facts stated in the article. Write no number, version, date or
  product, company or technology name that the article does not contain."""

# Short Korean lines; thinking is off, so this is the JSON answer only.
DEFAULT_MAX_TOKENS = 1024

# Latin-script words a line may use for its reader without the article
# containing them. Any other name, number or version not in the article drops
# the line, like an unseen term in a key point.
GENERIC_TERMS = {
    "ai", "api", "apis", "sdk", "it", "ui", "ux", "pm", "qa", "llm", "os", "gpu", "cpu",
    "ci", "cd", "ci/cd", "devops", "saas", "b2b", "b2c", "mvp",
}

# Seconds for the one request. The summary has a 1,500-second deadline within
# the 1,800-second SQS visibility timeout; this keeps the total under it with
# time left to send the result.
DEFAULT_TIMEOUT_SECONDS = 120


def build_impacts_prompt(article, summary):
    points = "\n".join(f"- {point['text']}" for point in summary["key_points"])
    return (
        f"Title: {article['title']}\nSource: {article['source']['site_name']}\n\n"
        f"Summary:\n{points}\n\nArticle:\n{article['content']['text']}"
    )


def impacts_request_body(model, article, summary, max_tokens=DEFAULT_MAX_TOKENS):
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": IMPACTS_PROMPT},
            {"role": "user", "content": build_impacts_prompt(article, summary)},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.3,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "news_impacts", "schema": IMPACTS_SCHEMA},
        },
        "chat_template_kwargs": {"enable_thinking": False},
    }


def check_impacts(impacts, rules):
    """Keep the lines the rule check passes; drop one that names a term the article lacks or repeats another line."""
    kept = {}
    for domain in DOMAINS:
        text = impacts[domain].strip()
        unseen = [term for term in rules.check(text).unseen if term.casefold() not in GENERIC_TERMS]
        if unseen:
            log.info("dropped the %s impact: %s not in the article", domain, unseen)
            continue
        if text in kept.values():
            log.info("dropped the %s impact: same as another domain", domain)
            continue
        kept[domain] = text
    return kept


class ImpactWriter:
    """Asks the summary model server for the impacts of one summarized article."""

    def __init__(self, summarizer, max_tokens=DEFAULT_MAX_TOKENS, timeout=DEFAULT_TIMEOUT_SECONDS):
        self.summarizer = summarizer
        self.max_tokens = max_tokens
        self.timeout = timeout

    def write(self, article, summary):
        """Return {domain: line} for the lines that passed, or None when none did.

        Never raises for a model or server failure: the summary is published
        either way.
        """
        try:
            backend = getattr(self.summarizer, "backend", None)
            if backend is not None:
                body = impacts_request_body(self.summarizer.model, article, summary, self.max_tokens)
                response = backend.complete(
                    body["messages"],
                    max_tokens=self.max_tokens,
                    temperature=body["temperature"],
                    thinking_budget=None,
                    timeout=self.timeout,
                    response_format=body["response_format"],
                )
            else:
                r = self.summarizer.http.post(
                    "/v1/chat/completions",
                    json=impacts_request_body(self.summarizer.model, article, summary, self.max_tokens),
                    timeout=self.timeout,
                )
                r.raise_for_status()
                response = r.json()
            choice = response["choices"][0]
            if choice["finish_reason"] != "stop":
                raise ValueError(f"generation ended with {choice['finish_reason']!r}")
            impacts = json.loads(choice["message"]["content"])
            err = validate_impacts(impacts)
            if err is not None:
                raise ValueError(f"invalid impacts schema: {err}")
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError) as e:
            log.warning("impacts failed for %s: %s", article["article_id"], e)
            return None

        kept = check_impacts(impacts, ArticleRules(article["title"], article["content"]["text"]))
        return kept or None
