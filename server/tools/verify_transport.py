#!/usr/bin/env python3
"""Bounded adversarial transport checks against a running bridge.

Uses at most one extra socket, 1 KiB of blank frames, two 100 KiB nested
frames, and a six-second keepalive. Point it only at a scratch map you own,
whose file name starts with uat-: python tools/verify_transport.py --port N
--map uat-NAME. No token, request bodies, local paths, or raw responses are
printed."""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import socket
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from battlemap_mcp.bridge_client import BridgeClient  # noqa: E402
from battlemap_mcp.errors import BridgePeerUntrustedError, MapReplacedError  # noqa: E402

# The keys an authenticated ping adds for other mods; the unauthenticated
# diagnostic ping must carry none of them.
MOD_KEYS = ("unofficial_patch", "soft_shadows", "animated_doors", "theme_search", "better_terrain")


def send(peer, value):
    peer.sendall(json.dumps(value).encode() + b"\n")


def read(peer):
    data = bytearray()
    while not data.endswith(b"\n"):
        part = peer.recv(1)
        if not part:
            raise EOFError
        data.extend(part)
    return json.loads(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--map", required=True)
    args = parser.parse_args()
    assert pathlib.Path(args.map).name.startswith("uat-")
    client = BridgeClient(port=args.port, timeout=6)
    status = client.request("get_status")
    assert pathlib.Path(status["map_file"]).name == pathlib.Path(args.map).name
    source = (
        pathlib.Path(__file__).resolve().parents[2]
        / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"
    )
    assert (
        client.request("ping")["bridge_sha256"]
        == hashlib.sha256(source.read_bytes().replace(b"\r", b"")).hexdigest()
    )

    def connect():
        return socket.create_connection(("127.0.0.1", args.port), timeout=6)

    identity = client.request("ping")
    assert pathlib.Path(identity["bridge_root"]).is_absolute()
    assert type(identity["process_id"]) is int and identity["process_id"] > 0
    with connect() as peer:
        send(peer, {"cmd": "ping"})
        diagnostic = read(peer)["result"]
        assert diagnostic["pong"] is True
        assert "bridge_root" not in diagnostic and "process_id" not in diagnostic
        assert not [key for key in MOD_KEYS if key in diagnostic], "mod state before auth"
    print("PASS runtime location and mod state require authenticated ping")

    def handshake(peer):
        return client._handshake(peer, time.monotonic() + 5)

    def envelope(nonces, body):
        return {
            "seq": 1,
            "payload": body,
            "auth": client._message_proof(client.token, "request", *nonces, body),
        }

    with connect() as peer:
        nonces = handshake(peer)
        original = envelope(nonces, json.dumps({"cmd": "get_status"}))
        altered = {**original, "payload": json.dumps({"cmd": "ping"})}
        send(peer, altered)
        assert read(peer).get("ok") is False
        send(peer, original)
        assert client._verify_response(read(peer), nonces)["ok"] is True
    print("PASS modified payload rejected; original request still verifies")

    with connect() as peer:
        nonces = handshake(peer)
        send(peer, original)
        assert read(peer).get("ok") is False
    print("PASS request replay across connections rejected")

    with connect() as peer:
        nonces = handshake(peer)
        body = json.dumps({"cmd": "synthetic-é漢字\n\u0000"}, ensure_ascii=False)
        frame = (json.dumps(envelope(nonces, body), ensure_ascii=False) + "\n").encode()
        # Split inside a multi-byte character, across editor updates.
        split = frame.index("é".encode()) + 1
        peer.sendall(frame[:split])
        time.sleep(0.08)
        peer.sendall(frame[split:] + frame)
        response = client._verify_response(read(peer), nonces)
        assert response["ok"] is False and "é漢字" in response["error"]
        assert peer.recv(1) == b"", "pipelined duplicate was not consumed with the session"
    print("PASS split UTF-8 and NUL round trip; pipelined duplicate receives no second response")

    for frame in (b"\n", b" \t\n"):
        with connect() as peer:
            started = time.monotonic()
            peer.sendall(frame * 256 + b'{"cmd":"ping"}\n')
            assert read(peer)["ok"] is True
            elapsed = time.monotonic() - started
            # 128 updates at the two-frame allowance. A generous threshold
            # permits up to 512 updates/s; the old unbudgeted loop was immediate.
            assert elapsed >= 0.25, "blank frames bypassed the frame allowance"
            print(f"PASS blank-frame allowance: 256 frames drained in {elapsed:.3f}s")

    # Godot 3.4.2's JSON parser recurses per bracket with no limit, so before
    # the depth bound one unauthenticated line could overflow the editor's
    # stack. Each case must answer AND leave the bridge answering.
    deep = "[" * 100_000
    with connect() as peer:
        peer.sendall(deep.encode() + b"\n")
        refused = read(peer)
        assert refused.get("ok") is False and "nested" in refused.get("error", ""), refused
    assert client.request("ping")["pong"]
    print("PASS unauthenticated deeply nested frame refused before parsing")

    with connect() as peer:
        nonces = handshake(peer)
        send(peer, envelope(nonces, deep))
        response = client._verify_response(read(peer), nonces)
        assert response["ok"] is False, response
    assert client.request("ping")["pong"]
    print("PASS authenticated deeply nested body refused before parsing")

    with connect() as peer:
        nonces = handshake(peer)
        nested: list = []
        for _ in range(62):
            nested = [nested]
        send(peer, envelope(nonces, json.dumps({"cmd": "ping", "nest": nested})))
        response = client._verify_response(read(peer), nonces)
        assert response["ok"] is True, "a body 64 deep was refused"
    print("PASS a body nested 64 deep is still served")

    # The bridge instance sits inside the MAC'd payload: an envelope whose
    # payload names another instance must fail verification.
    with connect() as peer:
        nonces = handshake(peer)
        send(peer, envelope(nonces, json.dumps({"cmd": "ping"})))
        reply = read(peer)
    verified = client._verify_response(reply, nonces)
    instance = verified["bridge_instance"]
    assert type(instance) is int and instance == identity["bridge_instance"], verified
    forged = json.loads(reply["payload"])
    forged["bridge_instance"] = instance + 1
    try:
        client._verify_response({**reply, "payload": json.dumps(forged)}, nonces)
    except BridgePeerUntrustedError:
        pass
    else:
        raise AssertionError("a reply naming another instance verified")
    print("PASS bridge_instance is inside the authenticated reply")

    # A pinned request reaches only its instance.
    with client.pinned(instance):
        assert client.request("ping")["pong"]
    try:
        with client.pinned(instance + 1):
            client.request("get_status")
    except MapReplacedError:
        pass
    else:
        raise AssertionError("a request pinned to another instance was served")
    print("PASS a request pinned to another instance is refused before it runs")

    def text_round_trip(label, value):
        made = client.request(
            "add_text", text=value, x=status["map_center"][0], y=status["map_center"][1]
        )
        try:
            read_back = client.request("get_element", id=made["id"])["text"]
        finally:
            client.request("delete_element", id=made["id"])
        assert read_back == value, f"{label}: {read_back!r} != {value!r}"
        print(f"PASS {label} text survives request and reply")

    text_round_trip("non-ASCII", "é漢字 Ω")
    text_round_trip("non-BMP", "dragon 🐉 lair")
    # Godot writes these raw (and a vertical tab as \v); the reply must parse.
    text_round_trip("control-character", "a\x01b\x0bc\x1fd\x7fe")

    # json.dumps cannot write 1e999, which Godot reads as infinity: send it raw.
    with connect() as peer:
        nonces = handshake(peer)
        center = status["map_center"]
        body = f'{{"cmd":"add_light","x":{center[0]},"y":{center[1]},"energy":1e999}}'
        send(peer, envelope(nonces, body))
        made = client._verify_response(read(peer), nonces)
    assert made.get("ok"), made
    try:
        light = client.request("get_element", id=made["result"]["id"])
    finally:
        client.request("delete_element", id=made["result"]["id"])
    assert light["energy"] is None and light["color"], light
    print("PASS a non-finite value in a reply arrives as null")

    with connect() as peer:
        started = time.monotonic()
        handshake(peer)
        peer.settimeout(0.15)
        closed = False
        while time.monotonic() - started < 6:
            try:
                peer.sendall(b" \n")
                if peer.recv(1) == b"":
                    closed = True
                    break
            except TimeoutError:
                pass
            except (ConnectionResetError, BrokenPipeError):
                closed = True
                break
        elapsed = time.monotonic() - started
        assert closed and 4.5 <= elapsed < 6, "hello/keepalive bypassed the absolute deadline"
    print(f"PASS unauthenticated hello plus keepalive closed after {elapsed:.3f}s")
    assert client.request("ping")["pong"]
    print("all transport checks passed; bridge remains responsive")


if __name__ == "__main__":
    main()
