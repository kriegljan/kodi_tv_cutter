#!/usr/bin/env python3
"""Tiny Kodi JSON-RPC client over TCP (port 9090) for driving Kodi in tests.

    kodirpc.py METHOD [JSON_PARAMS]
    kodirpc.py key 5            # remote number key (Input.ExecuteAction number5)
    kodirpc.py action pause     # any Kodi action name
    kodirpc.py shot NAME        # screenshot -> $KODI_SHOT_DIR/NAME.png
"""

import json
import os
import socket
import sys
import time

HOST, PORT = os.environ.get("KODI_HOST", "localhost"), int(os.environ.get("KODI_PORT", 9090))


_sock = None
_buf = b""
_next_id = 0


def call(method, params=None, timeout=10):
    """JSON-RPC call over one persistent TCP connection (many short connections
    crashed Kodi 21's TCP server in CTCPServer::Announce)."""
    global _sock, _buf, _next_id
    _next_id += 1
    req = {"jsonrpc": "2.0", "id": _next_id, "method": method}
    if params is not None:
        req["params"] = params
    for attempt in (1, 2):
        try:
            if _sock is None:
                _sock = socket.create_connection((HOST, PORT), timeout=timeout)
                _buf = b""
            _sock.settimeout(timeout)
            _sock.sendall(json.dumps(req).encode())
            while True:
                consumed = 0
                for obj, end in _split(_buf):
                    consumed = end
                    if obj.get("id") == _next_id:
                        _buf = _buf[end:]
                        return obj
                _buf = _buf[consumed:]
                chunk = _sock.recv(65536)
                if not chunk:
                    raise ConnectionError("closed")
                _buf += chunk
        except (OSError, ConnectionError):
            _sock = None
            if attempt == 2:
                raise
    raise RuntimeError("no response")


def _split(buf):
    """Yield (object, end_offset) for each complete JSON object in *buf*."""
    dec, text, i = json.JSONDecoder(), buf.decode("utf-8", "replace"), 0
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        try:
            obj, j = dec.raw_decode(text, i)
        except ValueError:
            return
        yield obj, len(text[:j].encode("utf-8"))
        i = j


def main():
    cmd = sys.argv[1]
    if cmd == "key":
        r = call("Input.ExecuteAction", {"action": f"number{sys.argv[2]}"})
    elif cmd == "action":
        r = call("Input.ExecuteAction", {"action": sys.argv[2]})
    elif cmd == "shot":
        r = call("Input.ExecuteAction", {"action": "screenshot"})
        time.sleep(1.0)
    else:
        r = call(cmd, json.loads(sys.argv[2]) if len(sys.argv) > 2 else None)
    print(json.dumps(r.get("result", r)))


if __name__ == "__main__":
    main()
