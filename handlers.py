"""Handler registration."""
import channel
import ops
import pairs
import user


def register_all(client, ctx) -> None:
    channel.register(client, ctx)
    pairs.register(client, ctx)
    ops.register(client, ctx)
    user.register(client, ctx)   # last: contains the catch-all support relay
