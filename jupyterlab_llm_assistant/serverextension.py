"""Forward old Jupyter Server configurations to the single Pi RPC backend."""

from pi_rpc.serverextension import load_jupyter_server_extension

__all__ = ["load_jupyter_server_extension"]
