"""Archive-side custody of sealed choices and the single joint reveal."""

import json

from app.fulfillment.session import CloseContext
from app.scripts.blind import attest_reveal, verify_seal
from app.service import Problem, SEATS, json_text, transaction


def initialize_blind_archive(connection):
    connection.executescript('''
        CREATE TABLE IF NOT EXISTS blind_deposits (
            scene_id TEXT NOT NULL,
            seat TEXT NOT NULL CHECK (seat IN ('E', 'W')),
            seal_id TEXT NOT NULL,
            fragment_id TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY (scene_id, seat)
        );
        CREATE TABLE IF NOT EXISTS blind_reveals (
            scene_id TEXT PRIMARY KEY NOT NULL,
            payload TEXT NOT NULL
        );
    ''')


def _deposit_row(connection, scene_id, seat):
    return connection.execute(
        'SELECT seal_id, fragment_id, payload FROM blind_deposits WHERE scene_id = ? AND seat = ?',
        (scene_id, seat)).fetchone()


def find_deposit(connection, scene_id, seat):
    row = _deposit_row(connection, scene_id, seat)
    if row is None:
        return None
    return {'seal_id': row['seal_id'], 'fragment_id': row['fragment_id'],
            'seal': json.loads(row['payload'])}


def deposit_seal(connection, context: CloseContext, seal, key):
    if not context.manifest.blind:
        raise Problem(409, 'scene_not_blind')
    scene_id = context.scene_id
    seat, seal_id, fragment_id = verify_seal(scene_id, context.manifest, seal, key)
    payload = json_text(seal)
    with transaction(connection):
        previous = _deposit_row(connection, scene_id, seat)
        if previous is not None:
            if previous['payload'] != payload:
                raise Problem(409, 'blind_deposit_conflict')
            return {'scene_id': scene_id, 'seat': seat, 'seal_id': previous['seal_id']}
        connection.execute('INSERT INTO blind_deposits VALUES (?, ?, ?, ?, ?)',
                           (scene_id, seat, seal_id, fragment_id, payload))
    return {'scene_id': scene_id, 'seat': seat, 'seal_id': seal_id}


def _missing(connection, scene_id):
    present = {row['seat'] for row in connection.execute(
        'SELECT seat FROM blind_deposits WHERE scene_id = ?', (scene_id,))}
    return [seat for seat in SEATS if seat not in present]


def _build_reveal(connection, context, key):
    scene_id = context.scene_id
    choices = {}
    for seat in SEATS:
        row = _deposit_row(connection, scene_id, seat)
        choices[seat] = {'seal_id': row['seal_id'], 'fragment_id': row['fragment_id']}
    return attest_reveal(scene_id, context.manifest.issue_id, choices, key)


def get_or_create_reveal(connection, context, key):
    scene_id = context.scene_id
    row = connection.execute('SELECT payload FROM blind_reveals WHERE scene_id = ?',
                             (scene_id,)).fetchone()
    if row is not None:
        return json.loads(row['payload']), []
    missing = _missing(connection, scene_id)
    if missing:
        return None, missing
    reveal = _build_reveal(connection, context, key)
    connection.execute('INSERT INTO blind_reveals VALUES (?, ?)', (scene_id, json_text(reveal)))
    return reveal, []


def reveal_status(connection, context, key):
    if not context.manifest.blind:
        raise Problem(409, 'scene_not_blind')
    with transaction(connection):
        reveal, missing = get_or_create_reveal(connection, context, key)
        if reveal is None:
            return 202, {'scene_id': context.scene_id, 'missing_seats': missing}
        return 200, reveal
