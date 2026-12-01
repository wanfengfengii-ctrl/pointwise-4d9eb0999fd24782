import json
from copy import deepcopy

from tests import Exhibit, sample_draft


def fixture_draft():
    draft = sample_draft()
    west = deepcopy(next(item for item in draft["fragments"] if item["id"] == "W_AB"))
    west["id"] = "W_AB2"
    draft["fragments"].append(west)
    draft["choices"]["W"].append(west["id"])
    return draft


def expect(actual, expected):
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def collect(exhibit, scene, seal, status=200):
    return exhibit.request("archive", "/blind-deposit",
                           body={"scene_id": scene, "seal": seal}, status=status)


def install(exhibit, scene, seat, reveal, status=200):
    return exhibit.request(seat, "/blind-install",
                           body={"scene_id": scene, "reveal": reveal}, status=status)


def run_scene(exhibit, scene, selected, order, assigned, *, stale=None, other=None):
    issue_params = {"scene_id": scene, "issue_id": f"issue-{scene}", "revision_id": "R1", "blind": True}
    params = {"scene_id": scene}
    issued = exhibit.request("issuing", "/issue", body=issue_params)
    for seat in order:
        exhibit.request(seat, "/accept", body={**params, "ticket": issued["tickets"][seat]})
    exhibit.stop("issuing")
    exhibit.stop("archive")

    seals = {}
    first, second = order
    alternatives = {"E_A": "E_B", "E_B": "E_A", "W_AB": "W_AB2", "W_AB2": "W_AB"}
    for seat in order:
        choice = {**params, "request_id": f"choice-{scene}-{seat}", "fragment_id": selected[seat]}
        initial = exhibit.request(seat, "/blind-choice", body=choice)
        exhibit.restart(seat)
        seals[seat] = exhibit.request(seat, "/blind-choice", body=choice)
        expect(seals[seat], initial)
        expect(seals[seat]["seat"], seat)
        expect(seals[seat]["scene_id"], scene)
        exhibit.request(seat, "/blind-choice",
                        body={**choice, "fragment_id": alternatives[selected[seat]]}, status=409)
        exhibit.speak(scene, seat, selected[seat], status=409)

    exhibit.start("archive")
    if other is not None:
        other_seal, other_reveal = other
        collect(exhibit, scene, other_seal, status=422)
        install(exhibit, scene, first, other_reveal, status=422)
    original = seals[first]
    collect(exhibit, scene, {**original, "seal_id": original["seal_id"] + "-changed"}, status=422)
    acknowledgement = collect(exhibit, scene, original)
    expect(acknowledgement, {**params, "seat": first, "seal_id": original["seal_id"]})
    exhibit.restart("archive")
    expect(collect(exhibit, scene, original), acknowledgement)
    waiting = exhibit.request("archive", "/blind-reveal", query=params, status=202)
    expect(waiting, {**params, "missing_seats": [second]})
    collect(exhibit, scene, seals[second])
    reveal = exhibit.request("archive", "/blind-reveal", query=params)
    expect(reveal["scene_id"], scene)
    expect(reveal["issue_id"], issue_params["issue_id"])
    expect(reveal["choices"], {seat: {"seal_id": seals[seat]["seal_id"], "fragment_id": selected[seat]}
                               for seat in order})
    exhibit.restart("archive")
    expect(exhibit.request("archive", "/blind-reveal", query=params), reveal)
    expect(collect(exhibit, scene, original), acknowledgement)
    if stale is not None:
        exhibit.receive(scene, stale, status=422)
    exhibit.stop("archive")

    returned = {}
    for seat, peer in (order, order[::-1]):
        exhibit.stop(peer)
        exhibit.speak(scene, seat, selected[seat], status=409)
        expect(install(exhibit, scene, seat, reveal), reveal)
        exhibit.speak(scene, seat, alternatives[selected[seat]], status=409)
        returned[seat] = exhibit.speak(scene, seat, selected[seat])
        exhibit.restart(seat)
        expect(exhibit.speak(scene, seat, selected[seat]), returned[seat])
        exhibit.start(peer)

    exhibit.start("archive")
    expect(exhibit.receive(scene, returned[first])["receipt"], returned[first])
    expect(exhibit.seal(scene), {**params, "status": "pending", "missing_seats": [second]})
    expect(exhibit.receive(scene, returned[second])["receipt"], returned[second])
    book = exhibit.seal(scene)["book"]
    expect(book["blind_reveal"], reveal)
    expect({item["receipt"]["seat"]: item["receipt"] for item in book["performances"]}, returned)
    expect({item["obligation_id"]: item["seat"] for item in book["assignments"]}, assigned)
    exhibit.restart("archive")
    expect(exhibit.seal(scene)["book"], book)
    expect(exhibit.request("archive", "/book", query={"book_id": book["book_id"]}), book)
    print(json.dumps({"waiting": waiting, "revealed_choices": reveal["choices"],
                      "book_id": book["book_id"], "assignments": book["assignments"]}, ensure_ascii=False))
    return original, reveal


def main():
    draft = fixture_draft()
    with Exhibit() as control:
        control.prepare(draft)
        control.issue("intro")
        control.deliver("intro")
        stale = control.speak("intro", "E", "E_A")
    with Exhibit() as exhibit:
        exhibit.prepare(draft)
        other = run_scene(exhibit, "intro", {"E": "E_A", "W": "W_AB"}, ("E", "W"),
                          {"A": "E", "B": "W"}, stale=stale)
        exhibit.start("issuing")
        run_scene(exhibit, "outro", {"E": "E_B", "W": "W_AB2"}, ("W", "E"),
                  {"A": "W", "B": "E"}, other=other)


if __name__ == "__main__":
    main()
