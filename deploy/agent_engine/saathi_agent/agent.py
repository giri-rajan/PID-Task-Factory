"""Entry point for Agent Engine: the same coordinator the gateway's /api/ask uses (text).
The live voice loop stays in the Cloud Run gateway (Agent Engine bidi streaming is experimental)."""
from saathi.agents import root_agent  # noqa: F401
