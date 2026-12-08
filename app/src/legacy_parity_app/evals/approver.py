"""The person the agent can't be, scripted for the evals: releases approval-limit holds, rejects price changes."""

from itertools import count

import httpx

DECISIONS = {"S5": "release", "S2": "reject"}


class ScriptedApprover:
    def __init__(self, http: httpx.Client, token: str):
        self.http = http
        self.headers = {"Authorization": f"Bearer {token}"}
        self._keys = count()

    def act(self) -> list[dict]:
        response = self.http.get("/holds", headers=self.headers)
        response.raise_for_status()
        done = []
        for hold in response.json()["data"]["holds"]:
            action = DECISIONS.get(hold["rule"])
            if action is None:
                continue
            headers = self.headers | {"Idempotency-Key": f"approver-{hold['id']}-{next(self._keys)}"}
            result = self.http.post(f"/holds/{hold['id']}/{action}", headers=headers)
            done.append({"hold": hold["id"], "rule": hold["rule"], "action": action, "status": result.status_code})
        return done
