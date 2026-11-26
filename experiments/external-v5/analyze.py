"""Audit saved evaluations and charges; compute paired, domain-stratified intervals."""
import argparse
import hashlib
import json
import random
import statistics
import sys
from collections import Counter,defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
def load(path):
    return json.loads(path.read_text(encoding="utf8"))
PLAN = load(HERE/"plan.json")
sys.path.insert(0,str(HERE/"scorer"))
from benchmarks.workflow_search.answers_v2 import grade

METHODS=("fedot","camel","swarm","single")
TEST={t["id"]:t for t in PLAN["test"]}
ALL={t["id"]:t for part in ("search","confirmation","test") for t in PLAN[part]}
REPS=PLAN["replicates"]

def quantile(xs,p):
    xs=sorted(xs)
    i=(len(xs)-1)*p
    k=int(i)
    return xs[k]+(i-k)*(xs[min(k+1,len(xs)-1)]-xs[k])

def meter_stats(rows):
    tokens=Counter()
    costs=[]
    by_provider=Counter()
    finish_reasons=Counter()
    duration=[]
    for r in rows:
        if r["state"]=="completed":
            resp=r["response"]
            usage=resp["usage"]
            assert usage["cost"]==r["cost"]
            costs.append(Decimal(str(r["cost"])))
            for k in ("prompt_tokens","completion_tokens"):
                tokens[k]+=usage[k]
            by_provider[resp.get("provider","unspecified")]+=1
            finish_reasons[resp["choices"][0]["finish_reason"]]+=1
        duration.append(r["seconds"])
    return dict(attempts=len(rows),completed=len(costs),unknown_cost=len(rows)-len(costs),
                usd=float(sum(costs)),tokens=dict(tokens),providers=dict(by_provider),finish_reasons=dict(finish_reasons),request_seconds=sum(duration),
                span_seconds=(max(datetime.fromisoformat(r["finished"]) for r in rows)-
                              min(datetime.fromisoformat(r["started"]) for r in rows)).total_seconds() if rows else 0)

def audit(main):
    assert hashlib.sha256((HERE/"plan.json").read_bytes()).hexdigest()==load(HERE/"protocol.json")["plan_sha256"]
    all_ids=set()
    scores={}
    summary={}
    for m in METHODS:
        base=main/m
        rows=[load(p) for p in sorted((base/"rows").glob("*.json"))]
        calls=[load(p) for p in sorted((base/"calls").glob("*.json"))]
        for c in calls:
            if c["state"]=="completed":
                uid=c["response"]["id"]
                assert uid and uid not in all_ids
                all_ids.add(uid)
                assert c["body"]["model"]==PLAN["model"]
        for r in rows:
            assert r["score"]==grade(r["answer"],ALL[r["id"]]["answer"])[0]
        test=[r for r in rows if r["phase"]=="test"]
        s={(r["id"],r["rep"]):r["score"] for r in test}
        assert len(s)==len(test)==len(TEST)*REPS
        assert set(s)=={(i,r) for i in TEST for r in range(REPS)}
        scores[m]=s
        winners=[]
        for rep in range(REPS):
            if m=="fedot":
                selection=load(base/f"selection-{rep}.json")
                for name,phase in [("screen","screen"),("confirmation","confirm")]:
                    observed=Counter()
                    for r in rows:
                        if r["rep"]==rep and r["phase"]==phase:
                            observed[r["system"]]+=r["score"]
                    assert dict(observed)==selection[name]
                a,b=selection["screen"],selection["confirmation"]
                assert set(a)==set(PLAN["labels"])
                close={k for k in a if max(a.values())-a[k]<=1}
                assert close==set(selection["finalists"])
                winner=min(close,key=lambda k:(-a[k]-b.get(k,0),len(PLAN["workflows"][k]["nodes"]),k))
                assert winner==selection["winner"]
                assert {r["system"] for r in test if r["rep"]==rep}=={winner}
                winners.append(PLAN["labels"][winner])
            if m=="swarm":
                cand=[]
                for gen in range(2):
                    for i in range(2):
                        c=load(base/f"candidate-{rep}-{gen}-{i}.json")
                        observed=[r for r in rows if r["rep"]==rep and r["system"]==f"g{gen}p{i}"]
                        assert len(observed)==len({r["id"] for r in observed})==c["count"]==32
                        assert c["correct"]==sum(r["score"] for r in observed)
                        if not c["error"]:
                            cand.append((c["correct"],gen,i,c))
                winner=load(base/f"selection-{rep}.json")
                if cand:
                    _,gen,i,c=max(cand,key=lambda x:x[:3])
                    assert winner["position"]==[c["team"],c["code"]]
                    winners.append(dict(gen=gen,particle=i,train=c["correct"],roles=[x["Name"] for x in c["team"]["roles"]]))
                else:
                    assert winner["position"] is None
                    winners.append(None)
        search_meter=meter_stats([c for c in calls if c["category"]!="test"])
        test_meter=meter_stats([c for c in calls if c["category"]=="test"])
        summary[m]=dict(correct=sum(s.values()),evaluations=len(test),unique_tasks=len(TEST),accuracy=statistics.mean(s.values()),
                        by_repeat=[sum(s[i,r] for i in TEST) for r in range(REPS)],
                        by_domain={d:sum(r["score"] for r in test if TEST[r["id"]]["domain"]==d) for d in sorted({t["domain"] for t in TEST.values()})},
                        status=dict(Counter(r["status"] for r in test)),selection=winners,search=search_meter,test=test_meter,
                        usd_per_test=test_meter["usd"]/len(test),median_test_wall_seconds=statistics.median(r["seconds"] for r in test),
                        per_repeat_billing=[{phase:meter_stats([c for c in calls if c["id"].split("/")[1]==str(rep) and
                                    ((c["category"]=="test")== (phase=="test"))]) for phase in ["search","test"]} for rep in range(REPS)])
    paired={}
    for other in METHODS[1:]:
        strata=defaultdict(list)
        for i,t in TEST.items():
            diff=statistics.mean(scores["fedot"][i,r]-scores[other][i,r] for r in range(REPS))
            strata[t["domain"]].append(diff)
        point=sum(map(sum,strata.values()))/len(TEST)
        rng=random.Random(20261125)
        boot=[sum(sum(rng.choices(xs,k=len(xs))) for xs in strata.values())/len(TEST) for _ in range(20000)]
        paired[other]={"difference":point,"ci95":[quantile(boot,.025),quantile(boot,.975)],
                       "task_counts":dict(Counter("fedot_higher" if x>0 else "other_higher" if x<0 else "tie"
                                                  for xs in strata.values() for x in xs))}
    return dict(methods=summary,paired_fedot_minus=paired,distinct_provider_responses=len(all_ids))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("main",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    a.output.write_text(json.dumps(audit(a.main),ensure_ascii=False,indent=2)+"\n",encoding="utf8")
