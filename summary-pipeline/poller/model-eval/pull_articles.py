"""Save a few crawled messages from the news queue as files, without consuming them.

    uv run python model-eval/pull_articles.py --out /tmp/eval/articles
    uv run python model-eval/pull_articles.py --out /tmp/eval/articles --count 10

SQS has no peek: receiving a message raises its ApproximateReceiveCount by one
even though this script makes it visible again right away and never deletes
it. With maxReceiveCount = 3 that takes one retry away from each message, so
do not run this repeatedly against the same messages.

Credentials come from the usual AWS CLI chain (AWS_PROFILE, env vars).
"""

import argparse
import json
from pathlib import Path

import boto3


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="directory for <n>.json message bodies")
    parser.add_argument("--count", type=int, default=5, help="messages to receive (1-10)")
    parser.add_argument("--queue", default="scrolit-dev-news-crawled")
    parser.add_argument("--region", default="ap-northeast-2")
    args = parser.parse_args()
    if not 1 <= args.count <= 10:
        parser.error("--count must be between 1 and 10 (SQS receive limit)")

    args.out.mkdir(parents=True, exist_ok=True)
    sqs = boto3.client("sqs", region_name=args.region)
    queue_url = sqs.get_queue_url(QueueName=args.queue)["QueueUrl"]
    response = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=args.count,
        VisibilityTimeout=120,
        WaitTimeSeconds=5,
        MessageSystemAttributeNames=["ApproximateReceiveCount"],
    )
    messages = response.get("Messages", [])
    try:
        for i, m in enumerate(messages):
            (args.out / f"{i}.json").write_text(m["Body"], encoding="utf-8")
            body = json.loads(m["Body"])
            print(
                f"{i} {m['MessageId']} receive {m['Attributes']['ApproximateReceiveCount']} "
                f"{len(body['content']['text'])} chars | {body['source']['site_name']} | {body['title'][:70]}"
            )
    finally:
        # Make them visible again for the poller; nothing is deleted.
        for m in messages:
            sqs.change_message_visibility(QueueUrl=queue_url, ReceiptHandle=m["ReceiptHandle"], VisibilityTimeout=0)
    print(f"received {len(messages)} messages and released them")


if __name__ == "__main__":
    main()
