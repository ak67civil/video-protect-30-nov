"""Handler registration."""
import channel
import ops
import pairs
import storage
import user


def register_all(client, ctx) -> None:
    channel.register(client, ctx)
    pairs.register(client, ctx)
    storage.register(client, ctx)   # before ops: /database shows storage, not the stats page
    ops.register(client, ctx)
    user.register(client, ctx)   # last: contains the catch-all support relay
