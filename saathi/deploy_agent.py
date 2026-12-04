"""Deploy the text coordinator to Vertex AI Agent Engine and register it in Gemini Enterprise.

Agent Engine: `adk deploy agent_engine` packages deploy/agent_engine/saathi_agent together
with the saathi and pidfactory packages. Gemini Enterprise: the Discovery Engine assistant
API adds the deployed engine as an agent in an existing Gemini Enterprise app."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from . import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT_DIR = os.path.join(ROOT, "deploy", "agent_engine", "saathi_agent")


def deploy(display_name: str = "P&ID Saathi", update: bool = True) -> str:
    """Returns the reasoning engine resource name."""
    if not config.PROJECT:
        raise SystemExit("set GOOGLE_CLOUD_PROJECT first")
    cfg = {"env_vars": {"SAATHI_STORE": "google", "GOOGLE_GENAI_USE_VERTEXAI": "true",
                        "SAATHI_FLASH_MODEL": config.FLASH_MODEL, "SAATHI_PRO_MODEL": config.PRO_MODEL,
                        "SAATHI_SEARCH_DATASTORE": config.SEARCH_DATASTORE, "SAATHI_BUCKET": config.BUCKET,
                        "SAATHI_CHAT_SPACE": config.CHAT_SPACE}}
    with open(os.path.join(AGENT_DIR, ".agent_engine_config.json"), "w") as f:
        json.dump(cfg, f, indent=1)
    cmd = [os.path.join(os.path.dirname(sys.executable), "adk"), "deploy", "agent_engine",
           f"--project={config.PROJECT}", f"--region={config.LOCATION}", f"--display_name={display_name}",
           "--description=Voice-driven isolation workflows on plant drawings (text entry point)",
           "--extra_packages", os.path.join(ROOT, "saathi"), "--extra_packages", os.path.join(ROOT, "pidfactory"),
           "--otel_to_cloud"] + (["--update_if_exists"] if update else []) + [AGENT_DIR]
    print("$", " ".join(cmd))
    out = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(out.stdout[-4000:])
    sys.stderr.write(out.stderr[-4000:])
    if out.returncode:
        raise SystemExit(out.returncode)
    m = re.search(r"projects/[^/\s]+/locations/[^/\s]+/reasoningEngines/\d+", out.stdout + out.stderr)
    if not m:
        raise SystemExit("deployed, but the engine name was not in the output; pass it to register-agent")
    return m.group(0)


def register(engine: str, app_id: str, display_name: str = "P&ID Saathi") -> dict:
    """Add the Agent Engine agent to a Gemini Enterprise app (Discovery Engine engine)."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    url = (f"https://discoveryengine.googleapis.com/v1alpha/projects/{config.PROJECT}/locations/global/"
           f"collections/default_collection/engines/{app_id}/assistants/default_assistant/agents")
    body = {"displayName": display_name,
            "description": "Ask about plant drawings, isolation boundaries and permits. Every write is read "
                           "back first, and only the permit issuer can approve a permit.",
            "adkAgentDefinition": {"provisionedReasoningEngine": {"reasoningEngine": engine}}}
    r = AuthorizedSession(creds).post(url, json=body, headers={"x-goog-user-project": config.PROJECT}, timeout=60)
    r.raise_for_status()
    return r.json()
