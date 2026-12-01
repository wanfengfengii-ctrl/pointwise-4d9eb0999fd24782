from app.performance.blind_choice import blind_choice, initialize_blind_choices
from app.performance.blind_install import blind_install, initialize_blind_installs
from app.performance.intake import accept_ticket, initialize_held_tickets, load_held_ticket
from app.performance.receipts import find_receipt, initialize_receipts
from app.performance.speaking import speak
from app.service import (JSONHandler, Problem, SEATS, database, desk_arguments, fields,
                         read_key, run_server, seat_id, text)


def initialize_performance_desk(path, seat):
    with database(path) as connection:
        initialize_held_tickets(connection, seat)
        initialize_receipts(connection)
        initialize_blind_choices(connection)
        initialize_blind_installs(connection)


class PerformanceHandler(JSONHandler):
    def dispatch(self, method, path, value):
        settings = self.server.settings
        key, local = settings['key'], settings['seat']
        with database(settings['path'], readonly=(method == 'GET')) as connection:
            match method, path:
                case 'POST', '/accept':
                    fields(value, 'scene_id', 'ticket')
                    held = accept_ticket(connection, local, text(value['scene_id'], 'scene_id'),
                                         value['ticket'], key)
                    return 200, held.original
                case 'GET', '/held':
                    fields(value, 'scene_id')
                    return 200, load_held_ticket(connection, text(value['scene_id'], 'scene_id'), key).original
                case 'POST', '/speak':
                    fields(value, 'scene_id', 'seat', 'fragment_id', 'request_id')
                    result = speak(connection, local, text(value['scene_id'], 'scene_id'), seat_id(value['seat']),
                                   text(value['fragment_id'], 'fragment_id'),
                                   text(value['request_id'], 'request_id'), key)
                    return 200, result
                case 'GET', '/receipt':
                    fields(value, 'request_id')
                    original = find_receipt(connection, text(value['request_id'], 'request_id'))
                    if original is None:
                        raise Problem(404, 'receipt_not_found')
                    return 200, original
                case 'POST', '/blind-choice':
                    fields(value, 'scene_id', 'fragment_id', 'request_id')
                    seal = blind_choice(connection, local, text(value['scene_id'], 'scene_id'),
                                        text(value['fragment_id'], 'fragment_id'),
                                        text(value['request_id'], 'request_id'), key)
                    return 200, seal
                case 'POST', '/blind-install':
                    fields(value, 'scene_id', 'reveal')
                    reveal = blind_install(connection, local, text(value['scene_id'], 'scene_id'),
                                           value['reveal'], key)
                    return 200, reveal
        raise Problem(404, 'unknown_route')


def main(argv=None):
    parser = desk_arguments('Seat performance desk')
    parser.add_argument('--seat', choices=SEATS, required=True)
    args = parser.parse_args(argv)
    key = read_key(args.key)
    initialize_performance_desk(args.db, args.seat)
    run_server(PerformanceHandler, args.port, path=args.db, key=key, seat=args.seat)


if __name__ == '__main__':
    main()
