"""Jupyter Server extension entry point for pi RPC integration."""

import logging

from .bridge import PiRpcBridge

logger = logging.getLogger("pi_rpc")


def load_jupyter_server_extension(server_app):
    """Register pi RPC handlers and attach the bridge to the server app."""
    from .handlers import setup_handlers

    # Upgraded servers may still enable the previous extension name.
    if "pi_rpc_bridge" in server_app.web_app.settings:
        return
    bridge = PiRpcBridge()
    bridge.initialize_workspace()
    setup_handlers(server_app.web_app, bridge)
    server_app.web_app.settings["pi_rpc_bridge"] = bridge
    status = bridge.status()
    server_app.log.info(
        "Pi RPC extension loaded (command=%s, cwd=%s, available=%s)",
        status["command"],
        status["cwd"],
        status["available"],
    )
