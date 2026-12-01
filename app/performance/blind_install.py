"""Local installation of the jointly revealed choices at a seat desk."""

import json

from app.performance.blind_choice import locked_choice
from app.performance.intake import load_held_ticket
from app.scripts.blind import verify_reveal
from app.service import Problem, SEATS, json_text, transaction


def initialize_blind_installs(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS blind_installs (
        scene_id TEXT PRIMARY KEY NOT NULL REFERENCES held_tickets(scene_id),
        payload TEXT NOT NULL
    )''')


def installed_reveal(connection, scene_id):
    row = connection.execute('SELECT payload FROM blind_installs WHERE scene_id = ?',
                             (scene_id,)).fetchone()
    return None if row is None else json.loads(row['payload'])


def blind_install(connection, local_seat, scene_id, reveal, key):
    held = load_held_ticket(connection, scene_id, key)
    if held.ticket.seat != local_seat:
        raise Problem(422, 'wrong_seat')
    if not held.ticket.blind:
        raise Problem(409, 'scene_not_blind')
    reveal_scene, issue_id, choices = verify_reveal(reveal, key)
    if reveal_scene != scene_id:
        raise Problem(422, 'reveal_wrong_scene')
    if issue_id != held.ticket.issue_id:
        raise Problem(422, 'reveal_wrong_issue')
    if any(seat not in choices for seat in SEATS):
        raise Problem(422, 'reveal_incomplete')
    locked = locked_choice(connection, scene_id)
    if locked is None:
        raise Problem(409, 'blind_choice_missing')
    seal_id, fragment_id = choices[local_seat]
    if (seal_id, fragment_id) != (locked['seal_id'], locked['fragment_id']):
        raise Problem(422, 'reveal_seat_mismatch')
    payload = json_text(reveal)
    with transaction(connection):
        previous = installed_reveal(connection, scene_id)
        if previous is not None:
            if previous != reveal:
                raise Problem(409, 'blind_install_conflict')
            return previous
        connection.execute('INSERT INTO blind_installs VALUES (?, ?)', (scene_id, payload))
    return reveal
