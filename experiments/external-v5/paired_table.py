"""Create a paired task-level table from saved final responses."""
import csv
import sys
from pathlib import Path
from analyze import METHODS, REPS, TEST, load

def export(main,output):
    outcomes={}
    for method in METHODS:
        for p in (main/method/"rows").glob("*.json"):
            row=load(p)
            if row["phase"]=="test":
                outcomes[method,row["rep"],row["id"]]=row
    with output.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["task_id","domain","replicate","reference"]+
                   [m+"_"+k for m in METHODS for k in ("score","status","system")])
        for i,t in TEST.items():
            for rep in range(REPS):
                w.writerow([i,t["domain"],rep,t["answer"]]+
                           [outcomes[m,rep,i][k] for m in METHODS for k in ("score","status","system")])
if __name__=="__main__":
    export(Path(sys.argv[1]),Path(sys.argv[2]))
