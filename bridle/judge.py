"""Yes/no judgements as a probability, not a generated word: one token with logprobs, code owns the threshold.
A small model asked "is this claim supported?" in free text rubber-stamps; the probability of Yes vs No is calibratable."""
import json, math, urllib.request
from bridle import config

def _post(rt, body):
    m = rt.cfg["model"]
    req = urllib.request.Request(m["base_url"].rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + (config.secret(m["key"]) or "none")})
    with urllib.request.urlopen(req, timeout=60) as r: return json.load(r)

def p_yes(rt, context, question):
    """P(Yes) in 0..1 from the first token's top logprobs, or None if the server gives none (callers must cope)."""
    body = {"model": rt.cfg["model"]["model"], "max_tokens": 1, "temperature": 0, "logprobs": True, "top_logprobs": 5,
            "messages": [{"role": "user", "content": f"{context}\n\nQuestion: {question}\nAnswer with exactly one word, Yes or No."}]}
    try: top = _post(rt, body)["choices"][0]["logprobs"]["content"][0]["top_logprobs"]
    except (OSError, KeyError, IndexError, TypeError, ValueError): return None
    mass = {"yes": 0.0, "no": 0.0}
    for t in top:   # " Yes", "yes", "YES" all count; other tokens are ignored, the two sides are renormalised
        w = str(t.get("token", "")).strip().lower()
        if w in ("yes", "y"): mass["yes"] += math.exp(t["logprob"])
        elif w in ("no", "n"): mass["no"] += math.exp(t["logprob"])
    total = mass["yes"] + mass["no"]
    return mass["yes"] / total if total else None

def grounded(rt, claim, evidence, threshold=0.5):
    """Is the claim supported by the evidence? None when no judgement is available (don't block on that)."""
    p = p_yes(rt, f"Evidence:\n{evidence}", f"Does the evidence support this claim: {claim}")
    return None if p is None else p >= threshold

def selftest():
    import types
    global _post
    real, rt = _post, types.SimpleNamespace(cfg={"model": {"base_url": "http://x/v1", "model": "m", "key": ""}})
    def fake(tops):
        return lambda rt, body: {"choices": [{"logprobs": {"content": [{"top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in tops]}]}}]}
    try:
        _post = fake([(" Yes", 0.6), ("no", 0.1), ("The", 0.2)]); assert abs(p_yes(rt, "c", "q") - 0.6 / 0.7) < 1e-9
        assert grounded(rt, "claim", "ev") is True
        _post = fake([("No", 0.9), ("yes", 0.1)]); assert abs(p_yes(rt, "c", "q") - 0.1) < 1e-9 and grounded(rt, "c", "e") is False
        _post = fake([("Maybe", 0.9)]); assert p_yes(rt, "c", "q") is None and grounded(rt, "c", "e") is None
        _post = lambda rt, body: {"choices": [{"message": {"content": "Yes"}}]}; assert p_yes(rt, "c", "q") is None   # no logprobs
        def down(rt, body): raise OSError("refused")
        _post = down; assert p_yes(rt, "c", "q") is None
    finally: _post = real
