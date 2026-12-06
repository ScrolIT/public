from move_to_backlog import clean_attributes, move

CUTOFF = 1_000_000


class FakeSqs:
    """Two queues held in lists; receive hands out what is visible, once."""

    def __init__(self, source, fail_send=(), fail_delete=()):
        self.source = list(source)  # (id, body, sent_ms)
        self.backlog = []
        self.deleted = []
        self.released = []
        self.fail_send = set(fail_send)
        self.fail_delete = set(fail_delete)
        self.handed_out = set()

    def receive_message(self, QueueUrl, MaxNumberOfMessages, **kwargs):
        out = []
        for mid, body, sent in self.source:
            if mid in self.handed_out or len(out) == MaxNumberOfMessages:
                continue
            self.handed_out.add(mid)
            out.append(
                {
                    "MessageId": mid,
                    "ReceiptHandle": f"r-{mid}",
                    "Body": body,
                    "Attributes": {"SentTimestamp": str(sent)},
                }
            )
        return {"Messages": out} if out else {}

    def send_message(self, QueueUrl, MessageBody, **kwargs):
        if MessageBody in self.fail_send:
            raise RuntimeError("send failed")
        self.backlog.append(MessageBody)

    def delete_message_batch(self, QueueUrl, Entries):
        failed = []
        for e in Entries:
            mid = e["ReceiptHandle"].removeprefix("r-")
            if mid in self.fail_delete:
                failed.append({"Id": e["Id"], "Code": "X", "SenderFault": False})
            else:
                self.deleted.append(mid)
        return {"Failed": failed}

    def change_message_visibility_batch(self, QueueUrl, Entries):
        self.released += [e["ReceiptHandle"].removeprefix("r-") for e in Entries]
        return {"Failed": []}


def messages(n, sent):
    return [(f"m{sent}-{i}", f"body{sent}-{i}", sent) for i in range(n)]


def test_moves_old_messages_and_releases_new_ones():
    sqs = FakeSqs(messages(23, CUTOFF - 1) + messages(4, CUTOFF))
    counts = move(sqs, "src", "bk", CUTOFF)
    assert counts == {"moved": 23, "kept": 4, "send_failed": 0, "delete_failed": 0}
    assert sorted(sqs.backlog) == sorted(b for _, b, _ in messages(23, CUTOFF - 1))
    assert sorted(sqs.deleted) == sorted(m for m, _, _ in messages(23, CUTOFF - 1))
    assert sorted(sqs.released) == sorted(m for m, _, _ in messages(4, CUTOFF))


def test_failed_send_is_not_deleted():
    sqs = FakeSqs(messages(3, 0), fail_send={"body0-1"})
    counts = move(sqs, "src", "bk", CUTOFF)
    assert counts["moved"] == 2 and counts["send_failed"] == 1
    assert "m0-1" not in sqs.deleted


def test_failed_delete_is_counted():
    sqs = FakeSqs(messages(3, 0), fail_delete={"m0-2"})
    counts = move(sqs, "src", "bk", CUTOFF)
    assert counts["moved"] == 2 and counts["delete_failed"] == 1


def test_limit_stops_early():
    sqs = FakeSqs(messages(25, 0))
    counts = move(sqs, "src", "bk", CUTOFF, limit=12)
    assert counts["moved"] == 12 and len(sqs.backlog) == 12


def test_clean_attributes_drops_list_fields():
    received = {"a": {"DataType": "String", "StringValue": "x", "StringListValues": [], "BinaryListValues": []}}
    assert clean_attributes(received) == {"a": {"DataType": "String", "StringValue": "x"}}
