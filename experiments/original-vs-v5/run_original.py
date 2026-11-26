"""Run the historical FEDOT.Swarm preset against the frozen V5 heldout split."""
import argparse
import asyncio
import hashlib
import json
import os
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTERNAL = HERE.parent / "external-v5"
SOURCE = Path(os.environ["FEDOT_BASE_SOURCE"]).resolve()
for name in ("fedotmas", "fedotmas-llm", "fedotmas-meta"):
    sys.path.insert(0, str(SOURCE / "packages" / name / "src"))
sys.path.insert(0, str(EXTERNAL))
sys.path.insert(0, str(EXTERNAL / "scorer"))
from meter import CAPS, Meter, MODEL, PLAN, load, save
from benchmarks.workflow_search.answers_v2 import grade
import fedotmas
import fedotmas_llm
import fedotmas_meta
from fedotmas.engine import PluginDispatcher
from fedotmas.ext.plugins import ConcurrencyLimit
from fedotmas_llm import Call
from fedotmas_meta import compose, assemble, Catalog
from fedotmas_meta.presets import SwarmPreset
import importlib.util

def historical_entry():
    spec = importlib.util.spec_from_file_location("original_swarm_cli", SOURCE / "benchmarks/swarm/run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

CONFIG = load(HERE/"protocol.json")
BRIEF = "Build a team to solve competition algebra and intermediate algebra problems with an exact rational final answer. Members should contribute mathematical approaches, checks or corrections."
QUESTION = r"Solve this algebra problem. Give the final exact rational answer in \boxed{...}."
FINAL = r"Review the discussion and the problem. Verify the proposed solutions, correct errors if necessary, and give the final exact rational answer in \boxed{...}."

class Backend:
    def __init__(self, meter, scope, phase):
        self.meter, self.scope, self.phase = meter, scope, phase
        self.draws = Counter()

    async def complete(self, call, view):
        assert not call.tools
        prompt = call.prompt
        body = dict(model=MODEL,temperature=0.2,max_tokens=8192)
        if call.returns is not str:
            prompt += "\nReturn JSON matching this schema:\n"+json.dumps(call.returns.model_json_schema())
            body["response_format"] = {"type":"json_object"}
        body["messages"] = [{"role":"system","content":prompt},{"role":"user","content":call.input}]
        key = hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()[:24]
        ordinal = self.draws[key]
        self.draws[key] += 1
        data = await self.meter.request(f"{self.scope}/{key}/{ordinal}",body,self.phase)
        choice = data["choices"][0]
        if choice["finish_reason"] == "length" and call.returns is str:
            return ""
        if choice["finish_reason"] != "stop":
            raise ValueError("Incomplete provider output")
        content = choice["message"]["content"]
        return content if call.returns is str else call.returns.model_validate_json(content)

async def main(out,pilot):
    for module in (fedotmas,fedotmas_meta,fedotmas_llm):
        assert Path(module.__file__).resolve().is_relative_to(SOURCE),module.__file__
    assert hashlib.sha256((EXTERNAL/"plan.json").read_bytes()).hexdigest()==CONFIG["plan_sha256"]
    entry = historical_entry()
    CAPS["original"] = 0.1 if pilot else CONFIG["budget_usd"]
    meter = Meter(out,"original")
    tasks = [dict(id="pilot",question="What is twice the sum of 3 and 4?",answer="14")] if pilot else PLAN["test"]
    for rep,seed in enumerate(CONFIG["seeds"][:1] if pilot else CONFIG["seeds"]):
        def preset():
            return SwarmPreset(feed_width=12,min_active=2,max_active=4,rng=random.Random(seed))
        composition = await compose(BRIEF,preset(),llm=Backend(meter,f"{rep}/compose","compose"),
                                    count=10,batch=10,repairs=1,fallback=entry.handwritten(10))
        spec = composition.spec
        save(out/f"cast-{rep}.json",dict(spec=spec.model_dump(),attempts=composition.attempts,
                                            fell_back=composition.fell_back,rejected=list(composition.rejected)))
        limit = asyncio.Semaphore(12)
        async def solve(t):
            async with limit:
                scope=f"{rep}/test/{t['id']}"
                room=preset()
                plugins=PluginDispatcher([ConcurrencyLimit(2)])
                board=assemble(spec,Catalog(room))
                system=board.system(bind={"llm":Backend(meter,scope+"/board","discussion")},plugins=plugins)
                question=QUESTION+"\n\n"+t["question"]
                trial=await system.run(room.seed(question,sorted(spec.fill["personas"])),
                                       goal="__never__",budget=3,plugins=plugins)
                errors=[str(e.value) for s in trial.steps for e in s.errors]
                if errors:
                    raise RuntimeError(errors)
                posts=[(f.producer,f.value) for f in trial.view.query("post")]
                assert posts and len(trial.steps)==3
                prompt=question+"\n\nDiscussion:\n"+"\n".join(name+": "+val for name,val in posts)
                answer=await Backend(meter,scope+"/final","synthesis").complete(Call(FINAL,prompt),trial.view)
                score,status=grade(answer,t["answer"])
                save(out/"rows"/f"{rep}-{t['id']}.json",dict(rep=rep,id=t["id"],posts=posts,answer=answer,
                     score=int(score),status=status,rounds=[step.fired for step in trial.steps]))
        await asyncio.gather(*(solve(t) for t in tasks))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    parser.add_argument("--pilot",action="store_true")
    args=parser.parse_args()
    asyncio.run(main(args.out,args.pilot))
