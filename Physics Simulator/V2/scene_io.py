"""
scene_io.py - (de)serialise a whole world to/from plain dicts.

Used for both Save/Load (.json) and the in-memory Undo stack, so undo is
exactly "restore the scene as it was", springs included. Body ids in the
file are remapped on load (the world owns id assignment), and springs are
rewired through that map.
"""
from __future__ import annotations

from physics.body import RigidBody
from physics.world import PhysicsWorld, Spring, WorldSettings

SCHEMA_VERSION = 2


def world_to_dict(world: PhysicsWorld) -> dict:
    bodies = []
    for b in world.bodies:
        entry = b.to_dict()
        entry["id"] = b.id
        bodies.append(entry)
    return {
        "version": SCHEMA_VERSION,
        "settings": world.settings.to_dict(),
        "bodies": bodies,
        "springs": [s.to_dict() for s in world.springs],
    }


def world_from_dict(data: dict) -> PhysicsWorld:
    settings = WorldSettings.from_dict(data.get("settings", {}))
    world = PhysicsWorld(settings)
    id_map: dict[int, int] = {}
    for entry in data.get("bodies", []):
        body = RigidBody.from_dict(entry)
        old_id = entry.get("id")
        world.add_body(body)
        if old_id is not None:
            id_map[int(old_id)] = body.id
    for s_entry in data.get("springs", []):
        try:
            spring = Spring.from_dict(s_entry)
        except (KeyError, TypeError, ValueError):
            continue
        spring.a_id = id_map.get(spring.a_id, spring.a_id)
        spring.b_id = id_map.get(spring.b_id, spring.b_id)
        if world.get_body(spring.a_id) is None or world.get_body(spring.b_id) is None:
            continue
        world.add_spring(spring)
    return world
