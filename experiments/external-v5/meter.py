"""Record paid requests before sending, and replay completed responses by identity."""
import asyncio
import hashlib
import json
import os
import threading
import time
from pathlib import Path
from datetime import datetime, timezone

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MODEL = "openai/gpt-4.1-nano"
PLAN = json.loads((HERE / "plan.json").read_text(encoding="utf8"))
CAPS = {"fedot": 1.40, "swarm": 2.50, "camel": 0.80, "single": 0.25}

def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False), encoding="utf8")
    os.replace(tmp,path)

def load(path):
    return json.loads(path.read_text(encoding="utf8"))

def utc():
    return datetime.now(timezone.utc).isoformat()

class Meter:
    def __init__(self, directory, method):
        self.directory, self.method = directory, method
        self.calls = directory / "calls"
        self.calls.mkdir(parents=True,exist_ok=True)
        self.lock = threading.Lock()
        self.spent = sum((r["cost"] if r.get("cost") is not None else r["reserve"])
                         for r in map(load,self.calls.glob("*.json")))
        self.client = httpx.Client(timeout=httpx.Timeout(110,connect=15),trust_env=True)
        self.key = os.environ.get("OPENROUTER_API_KEY","")
        self.slots = threading.BoundedSemaphore(18)
        self.offline = os.environ.get("BENCH_OFFLINE") == "1"

    def post(self, identity, body, category):
        with self.slots:
            return self._post(identity, body, category)

    def _post(self, identity, body, category):
        assert body["model"] == MODEL and body["max_tokens"] <= 8192
        key = hashlib.sha256(identity.encode()).hexdigest()
        # The byte count bounds text tokens conservatively; retain margin for wrappers.
        reserve = (len(json.dumps(body).encode()) + 1024)*1e-7 + body["max_tokens"]*4e-7
        for attempt in range(3):
            p = self.calls / f"{key}-{attempt}.json"
            with self.lock:
                if p.exists():
                    old = load(p)
                    if old["body"] != body or old["category"] != category:
                        raise ValueError("Resume input changed for "+identity)
                    if old["state"] == "completed":
                        return old["response"]
                    if old["state"] == "retry":
                        continue
                    raise RuntimeError("Unresolved request "+identity)
                if self.offline:
                    raise RuntimeError("No recorded response for "+identity)
                if not self.key or self.spent + reserve > CAPS[self.method]:
                    raise RuntimeError("No key or experiment budget reached")
                self.spent += reserve
                row = dict(id=identity,category=category,body=body,started=utc(),reserve=reserve,
                           state="pending",cost=None,attempt=attempt)
                save(p,row)
            start = time.monotonic()
            try:
                res = self.client.post("https://openrouter.ai/api/v1/chat/completions",
                                       headers={"Authorization":"Bearer "+self.key},json=body)
                row["http"] = res.status_code
                res.raise_for_status()
                data = res.json()
                if not data.get("choices"):
                    raise RuntimeError("Provider returned no choices")
                cost = data["usage"].get("cost")
                if not isinstance(cost,(float,int)) or not 0 <= cost <= reserve:
                    raise ValueError("Unsettled provider cost")
                row.update(state="completed",response=data,cost=cost)
                with self.lock:
                    self.spent += cost-reserve
                return data
            except (httpx.TransportError,httpx.HTTPStatusError) as e:
                again = isinstance(e,httpx.TransportError) or row.get("http") in (408,429,500,502,503,504)
                row.update(state="retry" if again else "failed",error=type(e).__name__)
                if not again or attempt == 2:
                    raise
                time.sleep(2**attempt)
            except Exception as e:
                row.update(state="failed",error=type(e).__name__)
                raise
            finally:
                row.update(seconds=time.monotonic()-start,finished=utc())
                save(p,row)
        raise RuntimeError("Retry allowance exhausted")

    async def request(self, identity, body, category):
        return await asyncio.to_thread(self.post,identity,body,category)
