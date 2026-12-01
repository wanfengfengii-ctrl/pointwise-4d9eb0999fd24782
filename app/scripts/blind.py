"""Blind choice primitives shared by the seat and archive desks.

A sealed choice only exposes ``scene_id``, ``seat`` and a random fixed-width
``seal_id``; the chosen fragment stays inside the HMAC tag.  Archive desks,
which hold the venue key and the frozen candidate lists, recover the choice by
trying every candidate of the seat instead of carrying it in the open object.
"""

import hashlib
import hmac
import secrets

from app.service import Problem, json_text, seat_id, text

BLIND_PURPOSE = 'blind-seal'
REVEAL_PURPOSE = 'blind-reveal'
SEAL_ID_WIDTH = 16


def new_seal_id():
    return secrets.token_hex(SEAL_ID_WIDTH)


def _tag(purpose, value, key):
    message = json_text((purpose, value)).encode('ascii')
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def seal_proof(scene_id, seat, seal_id, fragment_id, issue_id, revision_id, key):
    payload = {
        'scene_id': scene_id, 'seat': seat, 'seal_id': seal_id,
        'fragment_id': fragment_id, 'issue_id': issue_id, 'revision_id': revision_id,
    }
    return _tag(BLIND_PURPOSE, payload, key)


def build_seal(ticket, fragment_id, seal_id, key):
    return {
        'scene_id': ticket.scene_id,
        'seat': ticket.seat,
        'seal_id': seal_id,
        'proof': seal_proof(ticket.scene_id, ticket.seat, seal_id, fragment_id,
                            ticket.issue_id, ticket.revision_id, key),
    }


def _public_fields(seal):
    if not isinstance(seal, dict):
        raise Problem(400, 'invalid_record')
    if set(seal) != {'scene_id', 'seat', 'seal_id', 'proof'}:
        raise Problem(400, 'invalid_fields', expected=sorted(['scene_id', 'seat', 'seal_id', 'proof']))
    proof = seal['proof']
    if not isinstance(proof, str) or len(proof) != 64 or not proof.isascii() or not proof.isalnum():
        raise Problem(422, 'invalid_proof')
    scene_id = text(seal['scene_id'], 'scene_id')
    seat = seat_id(seal['seat'])
    seal_id = text(seal['seal_id'], 'seal_id')
    return scene_id, seat, seal_id, proof


def verify_seal(scene_id, manifest, seal, key):
    """Return ``(seat, seal_id, fragment_id)`` for a seal compatible with the scene."""
    seal_scene, seat, seal_id, proof = _public_fields(seal)
    if seal_scene != scene_id:
        raise Problem(422, 'blind_seal_wrong_scene')
    revision = manifest.script.revision
    for candidate in revision.choices[seat]:
        expected = seal_proof(scene_id, seat, seal_id, candidate,
                              manifest.issue_id, revision.revision_id, key)
        if hmac.compare_digest(proof, expected):
            return seat, seal_id, candidate
    raise Problem(422, 'blind_seal_incompatible')


def attest_reveal(scene_id, issue_id, choices, key):
    payload = {'scene_id': scene_id, 'issue_id': issue_id, 'choices': choices}
    return {**payload, 'proof': _tag(REVEAL_PURPOSE, payload, key)}


def verify_reveal(value, key):
    if not isinstance(value, dict) or set(value) != {'scene_id', 'issue_id', 'choices', 'proof'}:
        raise Problem(422, 'invalid_reveal')
    proof = value['proof']
    if not isinstance(proof, str) or len(proof) != 64 or not proof.isascii() or not proof.isalnum():
        raise Problem(422, 'invalid_proof')
    payload = {name: item for name, item in value.items() if name != 'proof'}
    if not hmac.compare_digest(proof, _tag(REVEAL_PURPOSE, payload, key)):
        raise Problem(422, 'invalid_proof')
    scene_id = text(payload['scene_id'], 'scene_id')
    issue_id = text(payload['issue_id'], 'issue_id')
    choices = payload['choices']
    if not isinstance(choices, dict) or set(choices) != {'E', 'W'}:
        raise Problem(422, 'invalid_reveal')
    resolved = {}
    for seat in ('E', 'W'):
        entry = choices[seat]
        if not isinstance(entry, dict) or set(entry) != {'seal_id', 'fragment_id'}:
            raise Problem(422, 'invalid_reveal')
        resolved[seat] = (text(entry['seal_id'], 'seal_id'), text(entry['fragment_id'], 'fragment_id'))
    return scene_id, issue_id, resolved
