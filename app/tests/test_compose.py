import json

import yaml

from legacy_parity_app.api.auth import parse_tokens

from .conftest import ROOT


def compose():
    return yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]


def test_api_service_runs_uvicorn_on_localhost():
    api = compose()["api"]
    assert "legacy_parity_app.api.main:app" in " ".join(api["command"] if isinstance(api["command"], list) else [api["command"]])
    assert api["ports"] == ["127.0.0.1:8000:8000"]
    assert api["depends_on"]["db"]["condition"] == "service_healthy"


def test_api_safety_defaults_to_on():
    assert compose()["api"]["environment"]["PARITY_SAFETY"] == "${PARITY_SAFETY:-on}"


def test_api_tokens_are_valid_and_give_the_agent_no_approver_scope():
    tokens = parse_tokens(compose()["api"]["environment"]["PARITY_TOKENS"])
    scopes = {caller.name: caller.scopes for caller in tokens.values()}
    assert scopes["agent"] == {"requester", "receiver"} and scopes["approver"] == {"approver"}


def test_checks_run_root_tests_parity_and_app_tests():
    command = compose()["checks"]["command"]
    for part in ("pytest -q -m 'not git'", "python -m legacy_parity.parity", "--project app pytest -q app/tests"):
        assert part in command


def test_tokens_are_json_in_compose():
    json.loads(compose()["api"]["environment"]["PARITY_TOKENS"])


def test_checks_runs_agent_replay():
    assert "legacy_parity_app.evals --mode replay" in compose()["checks"]["command"]


def test_workflow_runs_compose_without_secrets():
    text = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert "--exit-code-from checks" in text and "secrets." not in text and "ANTHROPIC" not in text
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
