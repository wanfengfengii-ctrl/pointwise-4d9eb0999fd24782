"""Seat-local blind choices: the locked fragment never leaves the desk."""

import json

from app.performance.intake import load_held_ticket
from app.performance.selection import select_fragment
from app.scripts.blind import build_seal, new_seal_id
from app.service import Problem, json_text, transaction


def initialize_blind_choices(connection):
    connection.executescript('''
        CREATE TABLE IF NOT EXISTS blind_choices (
            scene_id TEXT NOT NULL REFERENCES held_tickets(scene_id),
            request_id TEXT NOT NULL,
            fragment_id TEXT NOT NULL,
            seal_id TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY (scene_id, request_id)
        );
        CREATE TABLE IF NOT EXISTS blind_installs (
            scene_id TEXT PRIMARY KEY NOT NULL REFERENCES held_tickets(scene_id),
            payload TEXT NOT NULL
        );
    ''')


def _find_choice(connection, scene_id, request_id=None):
    if request_id is None:
        row = connection.execute(
            'SELECT payload, fragment_id, seal_id FROM blind_choices WHERE scene_id = ? LIMIT 1',
            (scene_id,)).fetchone()
    else:
        row = connection.execute(
            'SELECT payload, fragment_id, seal_id FROM blind_choices WHERE scene_id = ? AND request_id = ?',
            (scene_id, request_id)).fetchone()
    if row is None:
        return None
    return {'seal': json.loads(row['payload']), 'fragment_id': row['fragment_id'],
            'seal_id': row['seal_id']}


def locked_choice(connection, scene_id):
    return _find_choice(connection, scene_id)


def blind_choice(connection, local_seat, scene_id, fragment_id, request_id, key):
    held = load_held_ticket(connection, scene_id, key)
    if held.ticket.seat != local_seat:
        raise Problem(422, 'wrong_seat')
    if not held.ticket.blind:
        raise Problem(409, 'scene_not_blind')
    fragment = select_fragment(held, local_seat, fragment_id)
    with transaction(connection):
        previous = _find_choice(connection, scene_id, request_id)
        if previous is not None:
            if previous['fragment_id'] != fragment_id:
                raise Problem(409, 'blind_choice_number_conflict')
            return previous['seal']
        locked = locked_choice(connection, scene_id)
        if locked is not None:
            raise Problem(409, 'blind_choice_locked')
        seal_id = new_seal_id()
        seal = build_seal(held.ticket, fragment.id, seal_id, key)
        connection.execute('INSERT INTO blind_choices VALUES (?, ?, ?, ?, ?)',
                           (scene_id, request_id, fragment.id, seal_id, json_text(seal)))
        return seal
