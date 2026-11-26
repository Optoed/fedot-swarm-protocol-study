"""Run the frozen V5 procedures with fresh model draws and the original engine."""
import argparse
import asyncio
import sys
import time
from pathlib import Path
from meter import ROOT, PLAN, MODEL, Meter, save

sys.path.insert(0, str(ROOT / "swarm-dev"))
from benchmarks.workflow_search.confirmed import WorkflowSpec, SharedRoots, JournalLLM, finalists, select
from benchmarks.workflow_search.answers_v2 import grade
from fedotmas_meta.workflow import execute_workflow
from fedotmas.engine.outcome import RunError

async def main(out,method,pilot):
    meter = Meter(out,method)
    specs = {k:WorkflowSpec.model_validate(v) for k,v in PLAN["workflows"].items()}
    single = next(k for k in specs if PLAN["labels"][k]=="single")
    tasks = dict(PLAN)
    if pilot:
        dummy = dict(id="pilot",question="What is twice the sum of 3 and 4?",answer="14",domain="pilot")
        tasks.update(search=[dummy],confirmation=[],test=[dummy])
    async def phase(rep, name, taskset, keys, sharing=False):
        async def one(t):
            scope = f"{method}/{rep}/{name}/{t['id']}"
            pool = SharedRoots(meter,MODEL,scope,t["question"],name)
            scores = {}
            for k in keys:
                llm = pool.workflow(k) if sharing else JournalLLM(meter,MODEL,scope+"/"+k,name)
                start = time.monotonic()
                try:
                    answer = await execute_workflow(specs[k], t["question"],llm)
                except RunError as e:
                    if e.errors and all(str(x.value)=="incomplete provider answer; charged response is preserved" for x in e.errors):
                        answer = ""
                    else:
                        raise
                score,status = grade(answer,t["answer"])
                scores[k] = int(score)
                save(out/"rows"/f"{rep}-{name}-{t['id']}-{k[:8]}.json",
                     dict(rep=rep,phase=name,id=t["id"],system=k,answer=answer,score=score,status=status,seconds=time.monotonic()-start))
            return scores
        values = await asyncio.gather(*(one(t) for t in taskset))
        return {k:sum(v[k] for v in values) for k in keys}

    for rep in range(1 if pilot else PLAN["replicates"]):
        winner = single
        if method == "fedot":
            screening = await phase(rep,"screen",tasks["search"],list(specs),True)
            close = finalists(screening,1)
            confirmation = await phase(rep,"confirm",tasks["confirmation"],close) if len(close)>1 else {}
            winner = select({k:screening[k]+confirmation.get(k,0) for k in close},specs)
            save(out / f"selection-{rep}.json",dict(screen=screening,finalists=close,confirmation=confirmation,winner=winner))
        await phase(rep,"test",tasks["test"],[winner])

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("method",choices=["fedot","single"])
    p.add_argument("directory",type=Path)
    p.add_argument("--pilot",action="store_true")
    args=p.parse_args()
    asyncio.run(main(args.directory,args.method,args.pilot))
