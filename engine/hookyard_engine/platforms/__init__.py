"""Shared helpers for platform adapters (publish and ads). No adapter here touches the network on its own:
every request goes through a Sender, and the sandbox Sender only records."""
