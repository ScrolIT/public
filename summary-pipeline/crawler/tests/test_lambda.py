"""The Lambda run loop with fake SQS and DynamoDB clients, no network or AWS."""

import json
import logging
from collections import Counter

import pytest

from scrolit_crawler.aws import DynamoSeenStore, PendingStore, SqsSender
from scrolit_crawler.feeds import Feed
from scrolit_crawler.fetch import FetchError, Page
from scrolit_crawler.lambda_handler import MessagesHeld, finish, run
from scrolit_crawler.message import MAX_CHARS, build_message

LONG = " ".join(["This sentence is part of a long article body."] * 60)


def _rss(*slugs):
    items = "".join(
        f"<item><title>{s} post</title><link>https://full.example/{s}</link>"
        f"<content:encoded><![CDATA[<p>{LONG}</p>]]></content:encoded></item>"
        for s in slugs
    )
    return (f'<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            f"<channel><title>Full</title>{items}</channel></rss>")


FEED = Feed("Full", "https://full.example/feed", "en")
QUEUE, DLQ, SEEN, PENDING = "https://sqs/main", "https://sqs/dlq", "seen", "pending"


class FakeFetcher:
    def __init__(self, *slugs):
        self.rss = _rss(*slugs)

    def get(self, url: str) -> Page:
        if url != FEED.rss_link:
            raise FetchError(f"HTTP 403 for {url}", 403)
        return Page(url=url, content=self.rss.encode())


class FakeSqs:
    """Fails every send while down, or the sends whose body mentions one of fail_urls."""

    def __init__(self, down=False, fail_urls=()):
        self.down = down
        self.fail_urls = set(fail_urls)
        self.sent: list[tuple[str, str]] = []
        self.attempts = 0

    def send_message(self, QueueUrl, MessageBody):
        self.attempts += 1
        if self.down or any(u in MessageBody for u in self.fail_urls):
            raise RuntimeError("SQS is down")
        self.sent.append((QueueUrl, MessageBody))
        return {"MessageId": str(len(self.sent))}

    def sent_urls(self):
        return [json.loads(body)["url"] for _, body in self.sent]


class FakeDynamo:
    class exceptions:
        class ConditionalCheckFailedException(Exception):
            pass

    def __init__(self):
        self.tables: dict[str, dict[str, dict]] = {SEEN: {}, PENDING: {}}

    def get_item(self, TableName, Key, ProjectionExpression=None, ExpressionAttributeNames=None):
        key = Key["article_id"]["S"]
        if key not in self.tables[TableName]:
            return {}
        item = self.tables[TableName][key]
        if ProjectionExpression:
            names = ExpressionAttributeNames or {}
            attrs = [names.get(p.strip(), p.strip()) for p in ProjectionExpression.split(",")]
            item = {k: v for k, v in item.items() if k in attrs}
        return {"Item": item}

    def put_item(
        self,
        TableName,
        Item,
        ConditionExpression=None,
        ExpressionAttributeNames=None,
        ExpressionAttributeValues=None,
    ):
        key = Item["article_id"]["S"]
        existing = self.tables[TableName].get(key)
        if ConditionExpression == "attribute_not_exists(article_id)":
            if existing is not None:
                raise self.exceptions.ConditionalCheckFailedException()
        elif ConditionExpression == "attribute_not_exists(article_id) OR (attribute_exists(#st) AND #st <> :sent)":
            st_attr = (ExpressionAttributeNames or {})["#st"]
            sent_val = (ExpressionAttributeValues or {})[":sent"]["S"]
            if existing is not None:
                st_val = existing.get(st_attr, {}).get("S")
                if st_val is None or st_val == sent_val:
                    raise self.exceptions.ConditionalCheckFailedException()
        elif ConditionExpression is not None:
            raise AssertionError(f"unsupported ConditionExpression in FakeDynamo: {ConditionExpression}")
        self.tables[TableName][key] = Item

    def transact_write_items(self, TransactItems):
        for op in TransactItems:
            self.put_item(**op["Put"])

    def scan(self, TableName, ConsistentRead=False, ExclusiveStartKey=None):
        # Two items per page, so the store has to follow LastEvaluatedKey.
        items = sorted(self.tables[TableName].values(), key=lambda i: i["article_id"]["S"])
        start = 0 if ExclusiveStartKey is None else 1 + next(
            n for n, i in enumerate(items) if i["article_id"] == ExclusiveStartKey["article_id"])
        page = items[start:start + 2]
        resp = {"Items": page}
        if start + 2 < len(items):
            resp["LastEvaluatedKey"] = {"article_id": page[-1]["article_id"]}
        return resp

    def delete_item(self, TableName, Key):
        self.tables[TableName].pop(Key["article_id"]["S"], None)

    def urls(self, table):
        return {i["url"]["S"] if "url" in i else json.loads(i["message"]["S"])["url"]
                for i in self.tables[table].values()}


def _run(fetcher, sqs, dynamo):
    return run([FEED], fetcher, DynamoSeenStore(dynamo, SEEN), SqsSender(sqs, QUEUE, DLQ),
               PendingStore(dynamo, PENDING, SEEN), max_per_feed=5, workers=2)


def test_new_articles_are_sent_then_recorded(caplog):
    caplog.set_level(logging.INFO, logger="scrolit_crawler")
    sqs, dynamo = FakeSqs(), FakeDynamo()
    total = _run(FakeFetcher("first", "second"), sqs, dynamo)

    assert total["sent_main"] == 2 and total["from_feed"] == 2
    assert [url for url, _ in sqs.sent] == [QUEUE, QUEUE]
    assert dynamo.urls(SEEN) == {"https://full.example/first", "https://full.example/second"}
    assert dynamo.tables[PENDING] == {}
    # Each sent article is logged with its link, so a run can be traced to articles.
    sent_logs = [r.getMessage() for r in caplog.records if " sent to " in r.getMessage()]
    assert sorted(sent_logs) == [
        "[Full] sent to main: https://full.example/first",
        "[Full] sent to main: https://full.example/second",
    ]


def test_second_run_sends_nothing():
    sqs, dynamo = FakeSqs(), FakeDynamo()
    fetcher = FakeFetcher("first", "second")
    _run(fetcher, sqs, dynamo)
    total = _run(fetcher, sqs, dynamo)
    assert total["skipped_seen"] == 2 and "sent_main" not in total
    assert len(sqs.sent) == 2


def test_failed_send_is_held_then_resent_after_it_left_the_feed(caplog):
    caplog.set_level(logging.INFO, logger="scrolit_crawler")
    dynamo = FakeDynamo()
    total = _run(FakeFetcher("first", "second"), FakeSqs(fail_urls=["full.example/second"]), dynamo)
    assert total["sent_main"] == 1 and total["send_error"] == 1 and total["held"] == 1
    assert dynamo.urls(PENDING) == {"https://full.example/second"}
    # Held articles count as seen, so crawl_feed() skips them from then on.
    assert dynamo.urls(SEEN) == {"https://full.example/first", "https://full.example/second"}

    # By the next run newer posts have pushed "second" out of the feed.
    sqs = FakeSqs()
    total = _run(FakeFetcher("third", "fourth", "first"), sqs, dynamo)
    assert total["resent_main"] == 1 and total["sent_main"] == 2 and total["skipped_seen"] == 1
    assert sqs.sent_urls() == ["https://full.example/second",
                               "https://full.example/third", "https://full.example/fourth"]
    assert dynamo.tables[PENDING] == {}
    assert "resent to main: https://full.example/second" in caplog.messages


def test_after_one_failed_send_the_rest_of_the_run_is_held_without_calling_sqs():
    sqs, dynamo = FakeSqs(down=True), FakeDynamo()
    total = _run(FakeFetcher("a", "b", "c"), sqs, dynamo)
    assert sqs.attempts == 1
    assert total["send_error"] == 1 and total["held"] == 3
    assert len(dynamo.tables[PENDING]) == 3


def test_resend_stops_at_the_first_failure_and_new_articles_are_held():
    dynamo = FakeDynamo()
    _run(FakeFetcher("a", "b", "c"), FakeSqs(down=True), dynamo)

    sqs = FakeSqs(down=True)
    total = _run(FakeFetcher("d", "a"), sqs, dynamo)
    assert sqs.attempts == 1
    assert total["resend_error"] == 1 and total["still_held"] == 3
    assert total["held"] == 1 and "send_error" not in total
    assert len(dynamo.tables[PENDING]) == 4


def test_held_messages_are_resent_oldest_first():
    dynamo = FakeDynamo()
    store = PendingStore(dynamo, PENDING, SEEN)
    for slug, crawled_at in [("late", "2026-10-29T03:00:00Z"), ("early", "2026-10-29T01:00:00Z"),
                             ("middle", "2026-10-29T02:00:00Z")]:
        store.hold(build_message(url=f"https://a.com/{slug}", site_name="A", feed_url="https://a.com/feed",
                                 title="T", author=None, published_at=None, crawled_at=crawled_at, text="body"))
    assert [m["url"] for m in store.messages()] == ["https://a.com/early", "https://a.com/middle",
                                                    "https://a.com/late"]


def test_finish_raises_while_anything_is_held():
    assert finish(Counter(sent_main=3), 1) == {"sent_main": 3}
    with pytest.raises(MessagesHeld):
        finish(Counter(held=1), 1)
    with pytest.raises(MessagesHeld):
        finish(Counter(still_held=2, resent_main=1), 1)


def test_finish_emits_emf_counts_without_counting_resends_as_new_articles(monkeypatch, capsys):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "scrolit-dev-crawler")
    total = Counter(from_feed=3, from_page=2, sent_main=4, sent_dlq=1,
                    resent_main=7, skipped_seen=20, feed_blocked=2, page_blocked=3,
                    feed_error=4, stale_feed=1)
    expected = dict(total)
    assert finish(total, 60) == expected
    event = json.loads(capsys.readouterr().out)
    assert event["FunctionName"] == "scrolit-dev-crawler"
    counts = {k: v for k, v in event.items() if k not in ("_aws", "FunctionName")}
    assert counts == {
        "ArticlesCollected": 5, "ArticlesSent": 4, "ArticlesSkippedSeen": 20, "ArticlesHeld": 0,
        "FetchBlocked": 5, "FeedErrors": 4, "FeedsStale": 1,
    }
    directive, = event["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == "ScrolIT/Crawler"
    assert directive["Dimensions"] == [["FunctionName"]]
    assert {m["Name"] for m in directive["Metrics"]} == set(counts)
    assert all(m["Unit"] == "Count" for m in directive["Metrics"])
    assert isinstance(event["_aws"]["Timestamp"], int)


def test_finish_emits_counts_before_raising_for_pending_messages(monkeypatch, capsys):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "scrolit-dev-crawler")
    with pytest.raises(MessagesHeld):
        finish(Counter(from_feed=3, held=3, still_held=2), 60)
    event = json.loads(capsys.readouterr().out)
    assert event["ArticlesCollected"] == 3
    assert event["ArticlesHeld"] == 3
    assert event["ArticlesSent"] == 0


def test_finish_emits_zeroes_on_a_run_without_articles(monkeypatch, capsys):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "scrolit-dev-crawler")
    finish(Counter(), 60)
    event = json.loads(capsys.readouterr().out)
    assert all(event[name] == 0 for name in [
        "ArticlesCollected", "ArticlesSent", "ArticlesSkippedSeen", "ArticlesHeld", "FetchBlocked",
        "FeedErrors", "FeedsStale",
    ])


def _message(text):
    return build_message(url="https://a.com/p", site_name="A", feed_url="https://a.com/feed", title="T",
                         author=None, published_at=None, crawled_at="2026-10-29T00:00:00Z", text=text)


def test_truncated_message_goes_to_dlq():
    sqs = FakeSqs()
    sender = SqsSender(sqs, QUEUE, DLQ)
    assert sender.send(_message("x" * (MAX_CHARS + 1))) == "dlq"
    assert sender.send(_message("x" * MAX_CHARS)) == "main"
    assert [url for url, _ in sqs.sent] == [DLQ, QUEUE]


def test_message_body_keeps_non_ascii_text():
    sqs = FakeSqs()
    SqsSender(sqs, QUEUE, DLQ).send(_message("한국어 본문"))
    assert "한국어 본문" in sqs.sent[0][1]


def test_dynamo_store_keeps_the_first_record():
    dynamo = FakeDynamo()
    store = DynamoSeenStore(dynamo, SEEN)
    assert not store.contains("a" * 64)
    store.add("a" * 64, "https://a.com/1", "A", "2026-10-29T00:00:00Z")
    store.add("a" * 64, "https://a.com/2", "A", "2026-10-29T01:00:00Z")
    assert store.contains("a" * 64)
    assert dynamo.tables[SEEN]["a" * 64]["url"]["S"] == "https://a.com/1"


def test_dynamo_store_records_failures_and_transitions_to_sent_on_recovery():
    dynamo = FakeDynamo()
    store = DynamoSeenStore(dynamo, SEEN)
    aid = "b" * 64

    # 1st and 2nd failures keep status='failed'; contains() remains False.
    assert store.record_failure(aid, "https://b.com/1", "B", "teaser_only", "2026-12-29T00:00:00Z", 3) == (1, False)
    assert store.lookup(aid) == ("failed", 1)
    assert not store.contains(aid)
    assert store.record_failure(aid, "https://b.com/1", "B", "too_short", "2026-12-29T01:00:00Z", 3) == (2, False)
    assert store.lookup(aid) == ("failed", 2)

    # Recovery via add() replaces the failed item with a plain sent item.
    store.add(aid, "https://b.com/1", "B", "2026-12-29T02:00:00Z")
    assert store.lookup(aid) == ("sent", 0)
    assert store.contains(aid)
    assert "status" not in dynamo.tables[SEEN][aid]

    # Once sent, a subsequent failure cannot overwrite it.
    assert store.record_failure(aid, "https://b.com/1", "B", "teaser_only", "2026-12-29T03:00:00Z", 3) == (0, False)
    assert store.lookup(aid) == ("sent", 0)


def test_lambda_run_abandons_and_skips_repeatedly_failing_articles():
    teaser_rss = (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>'
        '<item><title>Blocked</title><link>https://t.example/p</link>'
        '<description>Short teaser.</description></item></channel></rss>'
    )
    feed = Feed("T", "https://t.example/feed", "en")

    class CountingFetcher:
        def __init__(self):
            self.requested = []

        def get(self, url: str) -> Page:
            self.requested.append(url)
            if url == feed.rss_link:
                return Page(url=url, content=teaser_rss.encode())
            raise FetchError(f"HTTP 403 for {url}", 403)

    sqs, dynamo = FakeSqs(), FakeDynamo()
    for _ in range(3):
        fetcher = CountingFetcher()
        total = run([feed], fetcher, DynamoSeenStore(dynamo, SEEN), SqsSender(sqs, QUEUE, DLQ),
                    PendingStore(dynamo, PENDING, SEEN), max_per_feed=5, workers=2, max_fail_attempts=3)
        assert total["teaser_only"] == 1 and total["page_blocked"] == 1
        assert "https://t.example/p" in fetcher.requested

    fetcher = CountingFetcher()
    total = run([feed], fetcher, DynamoSeenStore(dynamo, SEEN), SqsSender(sqs, QUEUE, DLQ),
                PendingStore(dynamo, PENDING, SEEN), max_per_feed=5, workers=2, max_fail_attempts=3)
    assert total["skipped_failed"] == 1
    assert "teaser_only" not in total and "page_blocked" not in total
    assert fetcher.requested == [feed.rss_link]
