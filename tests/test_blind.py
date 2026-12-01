import unittest

from app.performance.receipts import PerformanceReceipt, encode_return, receipt_identifier
from tests import Exhibit, sample_draft


def blind_issue(exhibit, scene_id):
    return exhibit.request('issuing', '/issue',
                           body={'scene_id': scene_id, 'issue_id': f'issue-{scene_id}',
                                 'revision_id': 'R1', 'blind': True})


def deliver(exhibit, scene_id, issued):
    for seat in ('E', 'W'):
        exhibit.request(seat, '/accept',
                        body={'scene_id': scene_id, 'ticket': issued['tickets'][seat]})


def choose(exhibit, scene_id, seat, fragment_id, request_id=None, status=200):
    return exhibit.request(seat, '/blind-choice',
                           body={'scene_id': scene_id, 'fragment_id': fragment_id,
                                 'request_id': request_id or f'choice-{scene_id}-{seat}'}, status=status)


def deposit(exhibit, scene_id, seal, status=200):
    return exhibit.request('archive', '/blind-deposit',
                           body={'scene_id': scene_id, 'seal': seal}, status=status)


class BlindIssuingTests(unittest.TestCase):
    def test_blind_flag_and_replay_conflicts(self):
        with Exhibit() as exhibit:
            exhibit.prepare()
            issued = blind_issue(exhibit, 'b1')
            self.assertEqual(exhibit.request('issuing', '/issue', body={
                'scene_id': 'b1', 'issue_id': 'issue-b1', 'revision_id': 'R1', 'blind': True}), issued)
            self.assertEqual(issued['tickets']['E'].get('blind'), True)
            switched = exhibit.request('issuing', '/issue', body={
                'scene_id': 'b1', 'issue_id': 'issue-b1', 'revision_id': 'R1', 'blind': False}, status=409)
            self.assertEqual(switched['error'], 'blind_mode_conflict')
            bad_type = exhibit.request('issuing', '/issue', body={
                'scene_id': 'b2', 'issue_id': 'issue-b2', 'revision_id': 'R1', 'blind': 'yes'}, status=400)
            self.assertEqual(bad_type['error'], 'invalid_blind')
            normal = exhibit.issue('plain')
            self.assertNotIn('blind', normal['tickets']['E'])
            self.assertEqual(exhibit.request('issuing', '/issue', body={
                'scene_id': 'plain', 'issue_id': 'issue-plain', 'revision_id': 'R1',
                'blind': True}, status=409)['error'], 'blind_mode_conflict')

    def test_blind_endpoints_refuse_normal_scene(self):
        with Exhibit() as exhibit:
            exhibit.prepare()
            exhibit.issue('plain')
            exhibit.deliver('plain')
            self.assertEqual(choose(exhibit, 'plain', 'E', 'E_A', status=409)['error'], 'scene_not_blind')
            seal_proxy = {'scene_id': 'plain', 'seat': 'E', 'seal_id': 'x' * 32, 'proof': '0' * 64}
            self.assertEqual(deposit(exhibit, 'plain', seal_proxy, status=409)['error'], 'scene_not_blind')
            self.assertEqual(exhibit.request('archive', '/blind-reveal',
                                             query={'scene_id': 'plain'}, status=409)['error'],
                             'scene_not_blind')
            reveal_proxy = {'scene_id': 'plain', 'issue_id': 'issue-plain',
                            'choices': {'E': {'seal_id': 'a', 'fragment_id': 'E_A'},
                                        'W': {'seal_id': 'b', 'fragment_id': 'W_AB'}}, 'proof': '0' * 64}
            self.assertEqual(exhibit.request('E', '/blind-install',
                                             body={'scene_id': 'plain', 'reveal': reveal_proxy},
                                             status=409)['error'], 'scene_not_blind')


class BlindChoiceTests(unittest.TestCase):
    def _setup(self, exhibit, scene_id='b1'):
        exhibit.prepare()
        issued = blind_issue(exhibit, scene_id)
        deliver(exhibit, scene_id, issued)
        exhibit.stop('issuing')
        return issued

    def test_seal_hides_fragment_and_is_stable(self):
        with Exhibit() as exhibit:
            issued = self._setup(exhibit)
            first = choose(exhibit, 'b1', 'E', 'E_A')
            self.assertEqual(set(first), {'scene_id', 'seat', 'seal_id', 'proof'})
            self.assertEqual(first['scene_id'], 'b1')
            self.assertEqual(first['seat'], 'E')
            self.assertEqual(len(first['seal_id']), 32)
            self.assertEqual(len(first['proof']), 64)
            replay = choose(exhibit, 'b1', 'E', 'E_A')
            self.assertEqual(replay, first)
            exhibit.restart('E')
            self.assertEqual(choose(exhibit, 'b1', 'E', 'E_A'), first)
            self.assertEqual(choose(exhibit, 'b1', 'E', 'E_B', status=409)['error'],
                             'blind_choice_number_conflict')
            self.assertEqual(choose(exhibit, 'b1', 'E', 'E_A', request_id='other-number',
                                    status=409)['error'], 'blind_choice_locked')
            self.assertEqual(choose(exhibit, 'b1', 'E', 'NOPE', status=422)['error'],
                             'fragment_not_on_ticket')
            self.assertEqual(choose(exhibit, 'missing', 'E', 'E_A', status=404)['error'],
                             'held_ticket_not_found')
            self.assertEqual(exhibit.request('E', '/blind-choice',
                                             body={'scene_id': 'b1', 'fragment_id': 'E_A'},
                                             status=400)['error'], 'invalid_fields')
            ticket = issued['tickets']['E']
            # Public seal fields must never carry the frozen fragment identifiers.
            public_blob = first['seal_id'] + first['proof'] + first['scene_id']
            for fragment in ticket['fragments']:
                self.assertNotIn(fragment['id'], public_blob)

    def test_seals_for_distinct_choices_are_indistinguishable_in_shape(self):
        with Exhibit() as exhibit:
            self._setup(exhibit)
            seal_a = choose(exhibit, 'b1', 'W', 'W_AB', request_id='w1')
            exhibit.restart('W')
            seal_b = choose(exhibit, 'b1', 'W', 'W_AB', request_id='w1')
            self.assertEqual(seal_a, seal_b)
            self.assertEqual([len(seal_a[name]) for name in ('seal_id', 'proof')],
                             [len(seal_b[name]) for name in ('seal_id', 'proof')])


class BlindDepositAndRevealTests(unittest.TestCase):
    def _setup(self, exhibit, scene_id='b1'):
        exhibit.prepare()
        issued = blind_issue(exhibit, scene_id)
        deliver(exhibit, scene_id, issued)
        exhibit.stop('issuing')
        seals = {}
        for seat, fragment in (('E', 'E_A'), ('W', 'W_AB')):
            seals[seat] = choose(exhibit, scene_id, seat, fragment)
        return seals
    def test_deposit_validation_and_reveal_lifecycle(self):
        with Exhibit() as exhibit:
            seals = self._setup(exhibit)
            self.assertEqual(exhibit.request('archive', '/blind-reveal',
                                             query={'scene_id': 'b1'}, status=202),
                             {'scene_id': 'b1', 'missing_seats': ['E', 'W']})
            self.assertEqual(deposit(exhibit, 'b1', seals['E']),
                             {'scene_id': 'b1', 'seat': 'E', 'seal_id': seals['E']['seal_id']})
            self.assertEqual(deposit(exhibit, 'b1', seals['E']),
                             {'scene_id': 'b1', 'seat': 'E', 'seal_id': seals['E']['seal_id']})
            exhibit.restart('archive')
            self.assertEqual(exhibit.request('archive', '/blind-reveal',
                                             query={'scene_id': 'b1'}, status=202),
                             {'scene_id': 'b1', 'missing_seats': ['W']})
            tampered = {**seals['E'], 'seal_id': seals['E']['seal_id'][:-1] + '0'}
            self.assertEqual(deposit(exhibit, 'b1', tampered, status=422)['error'],
                             'blind_seal_incompatible')
            self.assertEqual(deposit(exhibit, 'b1', {**seals['W'], 'scene_id': 'other'},
                                     status=422)['error'], 'blind_seal_wrong_scene')
            malformed = {'scene_id': 'b1', 'seat': 'E', 'seal_id': seals['E']['seal_id']}
            self.assertEqual(deposit(exhibit, 'b1', malformed, status=400)['error'], 'invalid_fields')
            deposit(exhibit, 'b1', seals['W'])
            reveal = exhibit.request('archive', '/blind-reveal', query={'scene_id': 'b1'})
            self.assertEqual(reveal['scene_id'], 'b1')
            self.assertEqual(reveal['issue_id'], 'issue-b1')
            self.assertEqual(reveal['choices'], {
                'E': {'seal_id': seals['E']['seal_id'], 'fragment_id': 'E_A'},
                'W': {'seal_id': seals['W']['seal_id'], 'fragment_id': 'W_AB'}})
            exhibit.restart('archive')
            self.assertEqual(exhibit.request('archive', '/blind-reveal',
                                             query={'scene_id': 'b1'}), reveal)
            self.assertEqual(deposit(exhibit, 'b1', seals['E']),
                             {'scene_id': 'b1', 'seat': 'E', 'seal_id': seals['E']['seal_id']})
            self.assertEqual(exhibit.request('archive', '/blind-reveal',
                                             query={'scene_id': 'ghost'}, status=404)['error'],
                             'issued_scene_not_found')

    def test_west_first_ordering(self):
        with Exhibit() as exhibit:
            seals = self._setup(exhibit, 'b2')
            deposit(exhibit, 'b2', seals['W'])
            self.assertEqual(exhibit.request('archive', '/blind-reveal',
                                             query={'scene_id': 'b2'}, status=202),
                             {'scene_id': 'b2', 'missing_seats': ['E']})
            deposit(exhibit, 'b2', seals['E'])
            reveal = exhibit.request('archive', '/blind-reveal', query={'scene_id': 'b2'})
            self.assertEqual([seat for seat in reveal['choices']], ['E', 'W'])


class BlindSpeakAndBookTests(unittest.TestCase):
    def _full_blind_scene(self, exhibit, scene_id, east_fragment):
        exhibit.prepare()
        issued = blind_issue(exhibit, scene_id)
        deliver(exhibit, scene_id, issued)
        exhibit.stop('issuing')
        selected = {'E': east_fragment, 'W': 'W_AB'}
        seals = {seat: choose(exhibit, scene_id, seat, fragment)
                 for seat, fragment in selected.items()}
        for seat in ('E', 'W'):
            self.assertEqual(exhibit.speak(scene_id, seat, selected[seat], status=409)['error'],
                             'blind_reveal_not_installed')
        for seat, seal in seals.items():
            deposit(exhibit, scene_id, seal)
        reveal = exhibit.request('archive', '/blind-reveal', query={'scene_id': scene_id})
        exhibit.stop('archive')
        for seat in ('E', 'W'):
            self.assertEqual(exhibit.request(seat, '/blind-install',
                                             body={'scene_id': scene_id, 'reveal': reveal}), reveal)
            exhibit.restart(seat)
            self.assertEqual(exhibit.request(seat, '/blind-install',
                                             body={'scene_id': scene_id, 'reveal': reveal}), reveal)
        exhibit.start('archive')
        return selected, reveal

    def test_speak_gating_and_book_retention(self):
        with Exhibit() as exhibit:
            selected, reveal = self._full_blind_scene(exhibit, 'b1', 'E_A')
            self.assertEqual(exhibit.speak('b1', 'E', 'E_B', status=409)['error'],
                             'blind_fragment_locked')
            receipts = {seat: exhibit.speak('b1', seat, selected[seat]) for seat in ('E', 'W')}
            for seat, receipt in receipts.items():
                self.assertEqual(receipt['seal_id'], reveal['choices'][seat]['seal_id'])
            # A normal-scene receipt cannot count as blind evidence.  Build one for the
            # very same scene/number so every context check passes except the seal
            # binding, which must fail with 422.
            exhibit.start('issuing')
            exhibit.issue('plain')
            exhibit.deliver('plain')
            exhibit.stop('issuing')
            stale = exhibit.speak('plain', 'E', 'E_A', request_id='plain-request')
            self.assertIsNone(stale.get('seal_id'))
            from app.performance.receipts import PerformanceReceipt, encode_return
            rebuilt = PerformanceReceipt(
                scene_id='b1', issue_id=receipts['E']['issue_id'],
                revision_id=receipts['E']['revision_id'], seat='E',
                request_id=receipts['E']['request_id'],
                receipt_id=receipt_identifier('b1', receipts['E']['issue_id'], 'E',
                                               receipts['E']['request_id']),
                fragment_id='E_A', text=receipts['E']['text'], audio=receipts['E']['audio'])
            unbound = encode_return(rebuilt, exhibit.key)
            self.assertIsNone(unbound.get('seal_id'))
            self.assertEqual(exhibit.receive('b1', unbound, status=422)['error'],
                             'receipt_identity_mismatch')
            self.assertEqual(exhibit.receive('b1', receipts['E'])['receipt'], receipts['E'])
            self.assertEqual(exhibit.seal('b1'),
                             {'scene_id': 'b1', 'status': 'pending', 'missing_seats': ['W']})
            self.assertEqual(exhibit.receive('b1', receipts['W'])['receipt'], receipts['W'])
            sealed = exhibit.seal('b1')
            self.assertEqual(sealed['status'], 'sealed')
            book = sealed['book']
            self.assertEqual(book['blind_reveal'], reveal)
            self.assertEqual({item['obligation_id']: item['seat'] for item in book['assignments']},
                             {'A': 'E', 'B': 'W'})
            exhibit.restart('archive')
            self.assertEqual(exhibit.seal('b1'), sealed)
            self.assertEqual(exhibit.request('archive', '/book',
                                             query={'book_id': book['book_id']}), book)

    def test_alternative_choice_flips_assignment(self):
        with Exhibit() as exhibit:
            selected, reveal = self._full_blind_scene(exhibit, 'b2', 'E_B')
            receipts = {seat: exhibit.speak('b2', seat, selected[seat]) for seat in ('E', 'W')}
            for receipt in receipts.values():
                exhibit.receive('b2', receipt)
            book = exhibit.seal('b2')['book']
            self.assertEqual(book['blind_reveal'], reveal)
            self.assertEqual({item['obligation_id']: item['seat'] for item in book['assignments']},
                             {'A': 'W', 'B': 'E'})

    def test_install_rejects_foreign_reveal(self):
        with Exhibit() as exhibit:
            self._full_blind_scene(exhibit, 'b1', 'E_A')
            exhibit.start('issuing')
            other_prepare = sample_draft('R2')
            exhibit.prepare(other_prepare)
            other = blind_issue(exhibit, 'b9')
            deliver(exhibit, 'b9', other)
            other_seals = {seat: choose(exhibit, 'b9', seat, fragment)
                           for seat, fragment in (('E', 'E_A'), ('W', 'W_AB'))}
            for seal in other_seals.values():
                deposit(exhibit, 'b9', seal)
            other_reveal = exhibit.request('archive', '/blind-reveal', query={'scene_id': 'b9'})
            self.assertEqual(exhibit.request('E', '/blind-install',
                                             body={'scene_id': 'b1', 'reveal': other_reveal},
                                             status=422)['error'], 'reveal_wrong_scene')


class BlindEdgeCaseTests(unittest.TestCase):
    def _seals(self, exhibit, scene_id='b1'):
        exhibit.prepare()
        issued = blind_issue(exhibit, scene_id)
        deliver(exhibit, scene_id, issued)
        exhibit.stop('issuing')
        return {seat: choose(exhibit, scene_id, seat, fragment)
                for seat, fragment in (('E', 'E_A'), ('W', 'W_AB'))}

    def test_conflicting_second_deposit_is_409(self):
        with Exhibit() as exhibit:
            seals = self._seals(exhibit)
            deposit(exhibit, 'b1', seals['E'])
            forged = dict(seals['E'])
            forged['proof'] = 'f' * 64
            # A well-formed but different seal for the same seat cannot replace the first.
            from app.scripts.blind import seal_proof
            other_proof = seal_proof('b1', 'E', seals['E']['seal_id'], 'E_B',
                                     'issue-b1', 'R1', exhibit.key)
            second = {**seals['E'], 'proof': other_proof}
            self.assertEqual(deposit(exhibit, 'b1', second, status=409)['error'],
                             'blind_deposit_conflict')
            self.assertEqual(deposit(exhibit, 'b1', forged, status=422)['error'],
                             'blind_seal_incompatible')

    def test_seal_shape_and_length_do_not_leak_choice(self):
        import json as _json
        from app.service import json_text
        with Exhibit() as exhibit:
            exhibit.prepare()
            for scene in ('s1', 's2'):
                issued = blind_issue(exhibit, scene)
                deliver(exhibit, scene, issued)
            exhibit.stop('issuing')
            seal_a = choose(exhibit, 's1', 'E', 'E_A')
            seal_b = choose(exhibit, 's2', 'E', 'E_B')
            self.assertEqual(len(json_text(seal_a)), len(json_text(seal_b)))
            self.assertEqual(sorted(seal_a), sorted(seal_b))
            for seal in (seal_a, seal_b):
                self.assertEqual((len(seal['seal_id']), len(seal['proof'])), (32, 64))
            self.assertNotIn('E_A', _json.dumps(seal_a))
            self.assertNotIn('E_B', _json.dumps(seal_b))
            # Each seal verifies only inside its own scene and rejects the peer scene.
            self.assertEqual(deposit(exhibit, 's2', seal_a, status=422)['error'],
                             'blind_seal_wrong_scene')
            deposit(exhibit, 's1', seal_a)
            deposit(exhibit, 's2', seal_b)

    def test_legacy_issuing_database_migrates_blind_column(self):
        from app.service import database
        from app.issuing.desk import initialize_issuing_desk
        from app.issuing.tickets import initialize_tickets
        import sqlite3
        with Exhibit() as exhibit:
            exhibit.prepare()
            exhibit.issue('legacy')
            exhibit.stop('issuing')
            path = exhibit.issuing_db
            with sqlite3.connect(path) as raw:
                raw.execute('CREATE TABLE old_issued AS SELECT scene_id, issue_id, revision_id, snapshot FROM issued_scenes')
                raw.execute('DROP TABLE issued_scenes')
                raw.execute('''CREATE TABLE issued_scenes (
                    scene_id TEXT PRIMARY KEY NOT NULL,
                    issue_id TEXT UNIQUE NOT NULL,
                    revision_id TEXT NOT NULL,
                    snapshot TEXT NOT NULL)''')
                raw.execute('INSERT INTO issued_scenes SELECT * FROM old_issued')
                raw.execute('DROP TABLE old_issued')
            with database(path) as connection:
                initialize_tickets(connection)
                columns = {row[1] for row in connection.execute('PRAGMA table_info(issued_scenes)')}
                self.assertIn('blind', columns)
            exhibit.start('issuing')
            ticket = exhibit.ticket('legacy', 'E')
            self.assertNotIn('blind', ticket)
            replayed = exhibit.issue('legacy')
            self.assertEqual(replayed['tickets']['E'], ticket)


if __name__ == '__main__':
    unittest.main()
