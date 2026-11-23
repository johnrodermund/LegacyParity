"""Where two normalized captures differ."""

MISSING = object()


def differences(expected: list[dict], actual: list[dict]) -> list[str]:
    found = []
    for n in range(max(len(expected), len(actual))):
        want = expected[n] if n < len(expected) else MISSING
        got = actual[n] if n < len(actual) else MISSING
        action = (got if want is MISSING else want)["action"]
        found += [f"step {n + 1} {action}: {text}" for text in _compare(want, got, "")]
    return found


def _compare(want, got, path: str) -> list[str]:
    if isinstance(want, dict) and isinstance(got, dict):
        keys = [*want, *(k for k in got if k not in want)]
        children = [(want.get(k, MISSING), got.get(k, MISSING), f"{path}.{k}" if path else k) for k in keys]
    elif isinstance(want, list) and isinstance(got, list):
        children = [
            (want[i] if i < len(want) else MISSING, got[i] if i < len(got) else MISSING, f"{path}[{i}]")
            for i in range(max(len(want), len(got)))
        ]
    else:
        return [] if want == got else [f"{path + ': ' if path else ''}expected {_show(want)}, got {_show(got)}"]
    return [text for child in children for text in _compare(*child)]


def _show(value) -> str:
    return "nothing" if value is MISSING else repr(value)
