"""Reconcile distinct payments and quantify the CAMEL stopping-rule sensitivity."""
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from analyze import TEST,REPS,HERE,load,grade,quantile

def diagnostics(root):
    seen={}
    unknown=set()
    groups={}
    for group,dirs in [
        ("main",[root/"main"/m for m in ("fedot","camel","single","swarm")]),
        ("pilot",list((root/"pilot").iterdir())+[root/"pilot-first-swarm"]),
        ("sensitivity_extra",[root/"sensitivity"/"camel"]),
    ]:
        cost=Decimal(0)
        n=0
        missing=0
        for d in dirs:
            for p in (d/"calls").glob("*.json"):
                c=load(p)
                if c["state"]!="completed":
                    sig=(c["started"],c["id"],c["attempt"])
                    if sig not in unknown:
                        missing+=1
                        unknown.add(sig)
                    continue
                uid=c["response"]["id"]
                if uid in seen:
                    assert c["response"]==seen[uid]
                    continue
                seen[uid]=c["response"]
                n+=1
                cost+=Decimal(str(c["cost"]))
        groups[group]=dict(completed=n,known_usd=float(cost),unknown_attempts=missing)
    def rows(d):
        rs=[load(p) for p in (d/"rows").glob("*.json")]
        return {(r["rep"],r["id"]):r for r in rs if r["phase"]=="test"}
    old=rows(root/"main"/"camel")
    new=rows(root/"sensitivity"/"camel")
    fed=rows(root/"main"/"fedot")
    assert old.keys()==new.keys()==fed.keys() and len(new)==REPS*len(TEST)
    for (_,i),r in new.items():
        assert r["score"]==grade(r["answer"],TEST[i]["answer"])[0]
    dist=defaultdict(list)
    for i,t in TEST.items():
        dist[t["domain"]].append(sum(fed[r,i]["score"]-new[r,i]["score"] for r in range(REPS))/REPS)
    rng=random.Random(20261125)
    boot=[sum(sum(rng.choices(xs,k=len(xs))) for xs in dist.values())/len(TEST) for _ in range(20000)]
    changed=[dict(rep=r,id=i,old=old[r,i]["score"],new=new[r,i]["score"]) for r,i in sorted(new)
             if old[r,i]["answer"]!=new[r,i]["answer"]]
    main_times=[load(p) for p in (root/"main").glob("*/calls/*.json")]
    start=min(datetime.fromisoformat(c["started"]) for c in main_times)
    finish=max(datetime.fromisoformat(c.get("finished",c["started"])) for c in main_times)
    return dict(accounting=groups,known_usd=sum(g["known_usd"] for g in groups.values()),
                unknown_attempts=len(unknown),all_unique_paid_responses=len(seen),
                main_wall_seconds=(finish-start).total_seconds(),
                sensitivity=dict(correct_by_repeat=[sum(v["score"] for (r,i),v in new.items() if r==rep) for rep in range(REPS)],
                                 parsed=sum(r["status"]=="parsed" for r in new.values()),
                                 fedot_minus_scalar_camel=sum(map(sum,dist.values()))/len(TEST),
                                 ci95=[quantile(boot,.025),quantile(boot,.975)],changed=changed))

if __name__=="__main__":
    Path(sys.argv[2]).write_text(json.dumps(diagnostics(Path(sys.argv[1])),ensure_ascii=False,indent=2)+"\n",encoding="utf8")
