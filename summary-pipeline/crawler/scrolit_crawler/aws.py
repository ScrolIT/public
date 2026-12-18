"""SQS sending and the DynamoDB tables, used by the Lambda entry point.

Every class takes a boto3 client from the caller, so tests can pass fakes and
this module does not import boto3 itself.
"""

import json


class SqsSender:
    """Sends v1 messages to the queues named in common/README.md.

    A message whose content was truncated goes to the DLQ, every other one
    to the main queue. Over 80,000 characters most likely means a cleaning
    bug, so a person looks at it instead of the summarizer.
    """

    def __init__(self, client, queue_url: str, dlq_url: str):
        self._client = client
        self.queue_url = queue_url
        self.dlq_url = dlq_url

    def send(self, message: dict) -> str:
        """Sends one message and returns "main" or "dlq". Raises if the send fails."""
        to_dlq = message["content"]["truncated"]
        self._client.send_message(
            QueueUrl=self.dlq_url if to_dlq else self.queue_url,
            MessageBody=json.dumps(message, ensure_ascii=False),
        )
        return "dlq" if to_dlq else "main"


def _seen_item(article_id: str, url: str, site_name: str, emitted_at: str) -> dict:
    return {
        "article_id": {"S": article_id},
        "url": {"S": url},
        "site_name": {"S": site_name},
        "emitted_at": {"S": emitted_at},
    }


class DynamoSeenStore:
    """SeenStore kept in a DynamoDB table instead of SQLite.

    Lambda loses its disk after each run, so seen.db cannot carry over.
    The table's partition key is article_id (string); the other attributes
    are the same columns as seen.db.
    """

    def __init__(self, client, table_name: str):
        self._client = client
        self.table_name = table_name

    def contains(self, article_id: str) -> bool:
        resp = self._client.get_item(
            TableName=self.table_name,
            Key={"article_id": {"S": article_id}},
            ProjectionExpression="article_id",
        )
        return "Item" in resp

    def add(self, article_id: str, url: str, site_name: str, emitted_at: str) -> None:
        try:
            self._client.put_item(
                TableName=self.table_name,
                Item=_seen_item(article_id, url, site_name, emitted_at),
                # Keeps the first record, like INSERT OR IGNORE in seen.db.
                ConditionExpression="attribute_not_exists(article_id)",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            pass

    def close(self) -> None:
        pass


class PendingStore:
    """Messages that could not be sent, kept until a later run sends them.

    crawl_feed() only looks at a feed's newest entries, so an article whose
    send failed would be lost once newer posts pushed it out of that window.
    Holding the whole message here keeps it. The seen record is written in
    the same transaction, so crawl_feed() skips the article from then on and
    this store is the only path that sends it again.

    The partition key is article_id; crawled_at orders the messages and
    message is the v1 message as JSON, at most about 240 KB, under
    DynamoDB's 400 KB item limit.
    """

    def __init__(self, client, table_name: str, seen_table_name: str):
        self._client = client
        self.table_name = table_name
        self.seen_table_name = seen_table_name

    def hold(self, message: dict) -> None:
        self._client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": self.seen_table_name,
                        "Item": _seen_item(
                            message["article_id"], message["url"],
                            message["source"]["site_name"], message["crawled_at"],
                        ),
                    }
                },
                {
                    "Put": {
                        "TableName": self.table_name,
                        "Item": {
                            "article_id": {"S": message["article_id"]},
                            "crawled_at": {"S": message["crawled_at"]},
                            "message": {"S": json.dumps(message, ensure_ascii=False)},
                        },
                    }
                },
            ]
        )

    def messages(self) -> list[dict]:
        """Every held message, oldest first. The table is empty unless sends have failed."""
        items, page = [], {}
        while True:
            resp = self._client.scan(TableName=self.table_name, ConsistentRead=True, **page)
            items += resp.get("Items", [])
            if "LastEvaluatedKey" not in resp:
                break
            page = {"ExclusiveStartKey": resp["LastEvaluatedKey"]}
        items.sort(key=lambda i: i["crawled_at"]["S"])
        return [json.loads(i["message"]["S"]) for i in items]

    def release(self, article_id: str) -> None:
        self._client.delete_item(TableName=self.table_name, Key={"article_id": {"S": article_id}})
