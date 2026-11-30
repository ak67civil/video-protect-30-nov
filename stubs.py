"""Test helpers: stand-ins for third-party packages that are not installed locally."""
import sys
import types
from unittest.mock import MagicMock


def install_stubs() -> None:
    """Replace pyrogram/motor/pymongo with light fakes so the logic can be tested offline."""
    try:
        import pyrogram  # noqa: F401
        import motor  # noqa: F401
        return
    except ImportError:
        pass

    class RPCError(Exception):
        pass

    class FloodWait(RPCError):
        def __init__(self, value=1):
            super().__init__(f"flood {value}")
            self.value = value

    class ChatWriteForbidden(RPCError):
        pass

    names = [
        "pyrogram", "pyrogram.types", "pyrogram.enums", "pyrogram.raw", "pyrogram.raw.types",
        "pyrogram.raw.functions", "motor", "motor.motor_asyncio", "pymongo", "pymongo.errors",
    ]
    for name in names:
        sys.modules[name] = MagicMock(name=name)
    errors = types.ModuleType("pyrogram.errors")
    errors.RPCError, errors.FloodWait, errors.ChatWriteForbidden = RPCError, FloodWait, ChatWriteForbidden
    sys.modules["pyrogram.errors"] = errors
    sys.modules["pyrogram"].errors = errors
    pyerr = sys.modules["pymongo.errors"]
    pyerr.DuplicateKeyError = type("DuplicateKeyError", (Exception,), {})
    pyerr.BulkWriteError = type("BulkWriteError", (Exception,), {})


install_stubs()
