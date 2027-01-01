"""Publish per-run counts through CloudWatch Embedded Metric Format logs."""

import json
import time
from collections.abc import Mapping


def emit_metrics(counts: Mapping[str, int], function_name: str) -> None:
    values = {
        "ArticlesCollected": counts.get("from_feed", 0) + counts.get("from_page", 0),
        "ArticlesSent": counts.get("sent_main", 0),
        "ArticlesSkippedSeen": counts.get("skipped_seen", 0),
        "ArticlesHeld": counts.get("held", 0),
        "FetchBlocked": counts.get("feed_blocked", 0) + counts.get("page_blocked", 0),
        # Feeds skipped this run because they could not be fetched or had no
        # entries, whatever the cause; blocked feeds also count in FetchBlocked.
        "FeedErrors": counts.get("feed_error", 0),
        # Feeds whose newest entry is older than their stale_after_days.
        "FeedsStale": counts.get("stale_feed", 0),
    }
    # EMF must be a standalone JSON event; logging adds a non-JSON prefix.
    # FunctionName is the only dimension, so article URLs do not create series.
    print(json.dumps({
        "_aws": {
            "Timestamp": time.time_ns() // 1_000_000,
            "CloudWatchMetrics": [{
                "Namespace": "ScrolIT/Crawler",
                "Dimensions": [["FunctionName"]],
                "Metrics": [{"Name": name, "Unit": "Count"} for name in values],
            }],
        },
        "FunctionName": function_name,
        **values,
    }), flush=True)
