"""Bounded OSRM lookups for the local demo's public endpoints."""
from collections import OrderedDict
import os
import threading
import time

import requests

from build_route_cache import DEFAULT_ENDPOINT, ENDPOINT_ENV, fetch_route


_lock = threading.Lock()
_cache = OrderedDict()
_cooldown = {}
_next_request = 0.0


def lookup_road(mode, start, end, start_point, end_point, *, deadline):
    """Return an edge or None, serializing requests across all three profiles."""
    if start == end or start_point == end_point or "NIGHTWAY_HOME" in (start, end):
        return None
    endpoint = os.environ.get(ENDPOINT_ENV[mode], DEFAULT_ENDPOINT[mode]).strip().rstrip("/")
    if not endpoint or time.monotonic() >= deadline:
        return None
    key = (endpoint, mode, start, end, start_point, end_point)
    if not _lock.acquire(timeout=max(0, deadline - time.monotonic())):
        return None
    try:
        global _next_request
        now = time.monotonic()
        if key in _cache:
            expires, edge = _cache[key]
            if now < expires:
                _cache.move_to_end(key)
                return edge
            del _cache[key]
        if now < _cooldown.get(endpoint, 0):
            return None
        wait = max(0, _next_request - now)
        if now + wait + .35 >= deadline:
            return None
        if wait:
            time.sleep(wait)
        timeout = min(2.5, deadline - time.monotonic())
        if timeout <= 0:
            return None
        _next_request = time.monotonic() + 1.05
        nodes = {start: {"lat": start_point[0], "lng": start_point[1]},
                 end: {"lat": end_point[0], "lng": end_point[1]}}
        try:
            edge = fetch_route(requests, {"mode": mode, "from": start, "to": end}, nodes,
                               timeout=timeout, endpoint=endpoint,
                               snap_radius=80 if mode == "taxi" else 55)
        except RuntimeError:
            _cooldown[endpoint] = time.monotonic() + 20
            return None
        except ValueError:
            edge = None
        _cache[key] = (time.monotonic() + (1800 if edge else 90), edge)
        if len(_cache) > 256:
            _cache.popitem(last=False)
        return edge
    finally:
        _lock.release()


def add_display_geometry(data, *, selected=0, stored_edges=(), seconds=7):
    """Fill a limited set of road shapes for the map, without changing scores or route files."""
    modes = {"도보": "walk", "따릉이": "bike", "택시": "taxi"}
    paths = data.get("paretoPaths") or data["paths"]
    if not paths:
        return
    ordered = [paths[selected], *paths[:selected], *paths[selected + 1:]]
    deadline = time.monotonic() + seconds
    found = {
        (edge["mode"], edge["from"], edge["to"], (edge["fromLat"], edge["fromLng"]),
         (edge["toLat"], edge["toLng"])): edge for edge in stored_edges
    }
    lookups_left = 6
    for path in ordered:
        for step in path.get("steps", []):
            mode = modes.get(step.get("mode"))
            if not mode or step.get("geometry") or step["from"] == step["to"] or "NIGHTWAY_HOME" in (step["from"], step["to"]):
                continue
            key = (mode, step["from"], step["to"], (step["fromLat"], step["fromLng"]),
                   (step["toLat"], step["toLng"]))
            if key not in found and lookups_left and time.monotonic() < deadline:
                lookups_left -= 1
                found[key] = lookup_road(*key, deadline=deadline)
            edge = found.get(key)
            if edge:
                step["displayGeometry"] = [[lat, lng] for lng, lat in edge["geometry"]]
