"""ads plug-ins. One module per implementation; each defines a class named Plugin."""
from plugins.ads import meta


class Plugin(meta.Plugin):
    """Offline default: the Meta adapter's whole code path with no credentials. Sandbox on (default): requests are
    recorded and stats are simulated (flagged is_simulated). Sandbox off: refuses (no credentials, no network)."""
    name = "stub"
