from dataclasses import asdict, dataclass
import json

from app.service import Problem, attest, fields, json_text, record_id, seat_id, text, verified_body


@dataclass(frozen=True)
class PerformanceReceipt:
    scene_id: str
    issue_id: str
    revision_id: str
    seat: str
    request_id: str
    receipt_id: str
    fragment_id: str
    text: str
    audio: str
    seal_id: str | None = None


def receipt_identifier(scene_id, issue_id, seat, request_id, seal_id=None):
    return record_id('receipt', scene_id, issue_id, seat, request_id, seal_id)


def encode_return(receipt, key):
    return attest('performance-return', asdict(receipt), key)


def decode_return(value, key):
    value = verified_body('performance-return', value, key)
    blind_fields = ('seal_id',) if 'seal_id' in value else ()
    fields(value, 'scene_id', 'issue_id', 'revision_id', 'seat', 'request_id',
           'receipt_id', 'fragment_id', 'text', 'audio', *blind_fields)
    seal_id = value.get('seal_id')
    if seal_id is not None and not isinstance(seal_id, str):
        raise Problem(422, 'invalid_record')
    receipt = PerformanceReceipt(**{name: text(item, name) for name, item in value.items()
                                    if name != 'seal_id'}, seal_id=seal_id)
    seat_id(receipt.seat)
    if receipt.receipt_id != receipt_identifier(receipt.scene_id, receipt.issue_id,
                                                  receipt.seat, receipt.request_id, receipt.seal_id):
        raise Problem(422, 'receipt_identity_mismatch')
    return receipt


def initialize_receipts(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS performance_receipts (
        request_id TEXT PRIMARY KEY NOT NULL,
        scene_id TEXT UNIQUE NOT NULL REFERENCES held_tickets(scene_id),
        payload TEXT NOT NULL
    )''')


def store_first_receipt(connection, receipt, key):
    original = encode_return(receipt, key)
    connection.execute('INSERT INTO performance_receipts VALUES (?, ?, ?)',
                       (receipt.request_id, receipt.scene_id, json_text(original)))
    return original


def find_receipt(connection, request_id):
    row = connection.execute('SELECT payload FROM performance_receipts WHERE request_id = ?',
                             (request_id,)).fetchone()
    return None if row is None else json.loads(row['payload'])


def scene_has_receipt(connection, scene_id):
    return connection.execute('SELECT 1 FROM performance_receipts WHERE scene_id = ?',
                              (scene_id,)).fetchone() is not None
