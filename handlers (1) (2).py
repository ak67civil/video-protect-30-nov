"""Handler registration."""
import backup_setup
import channel
import joinreq
import limit_ui
import ops
import pairs
import peers
import storage
import supportgroup
import user


def register_all(client, ctx) -> None:
    channel.register(client, ctx)
    pairs.register(client, ctx)
    limit_ui.register(client, ctx)
    storage.register(client, ctx)   # before ops: /database shows storage, not the stats page
    ops.register(client, ctx)
    backup_setup.register(client, ctx)
    joinreq.register(client, ctx)
    peers.register(client, ctx)
    supportgroup.register(client, ctx)
    user.register(client, ctx)   # last: contains the catch-all support relay
