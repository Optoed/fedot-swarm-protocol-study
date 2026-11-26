"""Regrade both systems on the 48 paired problems and account for unique API responses."""
import csv
import json
import hashlib
import random
import statistics
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

HERE=Path(__file__).resolve().parent
SHARED=HERE.parent/"external-v5"
sys.path.insert(0,str(SHARED/"scorer"))
from benchmarks.workflow_search.answers_v2 import grade

def load(p):
    return json.loads(p.read_text(encoding="utf8"))

def billing(path,ids):
    totals={}
    for p in sorted(path.glob("*.json")):
        r=load(p)
        t=totals.setdefault(r["category"],dict(completed=0,unknown=0,usd=Decimal(0),input_tokens=0,output_tokens=0))
        if r["state"]!="completed":
            t["unknown"]+=1
            continue
        uid=r["response"]["id"]
        assert uid not in ids
        ids.add(uid)
        assert r["response"]["usage"]["cost"]==r["cost"]
        assert r["body"]["model"]=="openai/gpt-4.1-nano"
        t["completed"]+=1
        t["usd"]+=Decimal(str(r["cost"]))
        t["input_tokens"]+=r["response"]["usage"]["prompt_tokens"]
        t["output_tokens"]+=r["response"]["usage"]["completion_tokens"]
    return {k:v|{"usd":float(v["usd"])} for k,v in totals.items()}

def quantile(xs,p):
    v=(len(xs)-1)*p
    k=int(v)
    return xs[k]+(v-k)*(xs[min(k+1,len(xs)-1)]-xs[k])

def main(evidence,output):
    plan=load(SHARED/"plan.json")
    assert hashlib.sha256((SHARED/"plan.json").read_bytes()).hexdigest()==load(HERE/"protocol.json")["plan_sha256"]
    tasks={t["id"]:t for t in plan["test"]}
    assert len(tasks)==48
    refs=load(HERE/"v5-rows.json")
    v5={(r["rep"],r["id"]):r for r in refs}
    rows=[load(p) for p in (evidence/"main/rows").glob("*.json")]
    old={(r["rep"],r["id"]):r for r in rows}
    assert len(old)==len(rows)==len(v5)==len(refs)==96
    assert set(old)==set(v5)=={(r,i) for r in (0,1) for i in tasks}
    result={}
    for name,values in [("original",old),("v5",v5)]:
        for (rep,i),r in values.items():
            assert grade(r["answer"],tasks[i]["answer"])[0]==r["score"]
        result[name]={"correct":[sum(values[r,i]["score"] for i in tasks) for r in [0,1]],
                      "by_domain":{d:sum(row["score"] for (_,i),row in values.items() if tasks[i]["domain"]==d)
                                   for d in sorted({t["domain"] for t in tasks.values()})},
                      "parsed":sum(r["status"]=="parsed" for r in values.values())}
    strat=defaultdict(list)
    for i,t in tasks.items():
        strat[t["domain"]].append(statistics.mean(v5[r,i]["score"]-old[r,i]["score"] for r in (0,1)))
    rng=random.Random(20261125)
    boot=sorted(sum(sum(rng.choices(xs,k=len(xs))) for xs in strat.values())/48 for _ in range(20000))
    result["v5_minus_original"]={"difference_pp":sum(map(sum,strat.values()))/48*100,
       "ci95_pp":[quantile(boot,p)*100 for p in [.025,.975]],
       "task_counts":dict(Counter("v5_higher" if v>0 else "original_higher" if v<0 else "tied" for xs in strat.values() for v in xs))}
    ids=set()
    result["main_costs"]=billing(evidence/"main/calls",ids)
    result["pilot_costs"]=billing(evidence/"pilot/calls",ids)
    result["cast"]=[{k:load(evidence/"main"/f"cast-{r}.json")[k] for k in ["attempts","fell_back","rejected"]} for r in (0,1)]
    assert all(len(r["rounds"])==3 for r in rows)
    assert sum(len(r["posts"]) for r in rows)==result["main_costs"]["discussion"]["completed"]
    with (output/"paired.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f);w.writerow(["task_id","domain","repeat","reference","original_correct","v5_correct"])
        for r,i in sorted(old):
            w.writerow([i,tasks[i]["domain"],r,tasks[i]["answer"],old[r,i]["score"],v5[r,i]["score"]])
    (output/"results.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
if __name__=="__main__":
    main(Path(sys.argv[1]),Path(sys.argv[2]))
