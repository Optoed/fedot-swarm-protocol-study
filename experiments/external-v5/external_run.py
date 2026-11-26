"""Compare official CAMEL RolePlaying with a budgeted SwarmAgentic search on MATH."""
import argparse
import copy
import contextvars
import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import jsonschema
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from meter import Meter, MODEL, PLAN, ROOT, save, load
from forward import parse, execute, InvalidWorkflow

sys.path.insert(0,str(ROOT / "swarm-dev"))
from benchmarks.workflow_search.answers import boxed
from benchmarks.workflow_search.answers_v2 import grade

TASK = r"Solve the given algebra problem. Give your final exact rational answer in \boxed{...}."
scope = contextvars.ContextVar("scope")
reflection_size = contextvars.ContextVar("reflection_size", default=None)
logger = logging.getLogger("benchmark")
logger.disabled=True

@contextmanager
def calls(meter,identity,phase):
    tok=scope.set([meter,identity,phase,0])
    try:
        yield
    finally:
        scope.reset(tok)

class Truncated(ValueError):
    pass

def request(messages,temp,extra=None):
    state=scope.get()
    if state[3] >= 20 and "/bounded-update/" in state[1]:
        raise ValueError("Upstream update exceeded twenty model calls")
    identity=f"{state[1]}/call-{state[3]}"
    state[3]+=1
    body=dict(model=MODEL,messages=messages,temperature=temp,max_tokens=8192)
    body.update(extra or {})
    data=state[0].post(identity,body,state[2])
    if data["choices"][0]["finish_reason"]=="length":
        raise Truncated("Output limit")
    return data

def result_row(rep,phase,t,response,start,system,error=None):
    score,status=grade(response,t["answer"])
    return dict(rep=rep,phase=phase,id=t["id"],system=system,answer=response,score=int(score),
                status=error or status,seconds=time.monotonic()-start)

def camel_answer(question,scalar_stop=False):
    from camel.models import BaseModelBackend
    from camel.societies import RolePlaying
    from camel.types import ChatCompletion,ModelType
    from camel.utils import BaseTokenCounter

    class Counter(BaseTokenCounter):
        def count_tokens_from_messages(self,messages):
            # Conservative local context bound; billing always uses actual provider usage.
            return len(json.dumps(messages).encode("utf8"))+32

    class Backend(BaseModelBackend):
        def check_model_config(self):
            pass
        @property
        def token_counter(self):
            return Counter()
        @property
        def token_limit(self):
            return 1000000
        def run(self,messages):
            return ChatCompletion.model_validate(request(messages,0.2))

    rp=RolePlaying("mathematician","mathematics teacher",with_task_specify=False,
                   model=Backend(ModelType.GPT_4O_MINI),task_prompt=TASK+"\n\n"+question)
    msg=rp.init_chat("Give the mathematician an instruction to solve the entire problem and return the boxed final answer.")
    answer=""
    for _ in range(3):
        assistant,user=rp.step(msg)
        if assistant.terminated or not assistant.msgs:
            break
        msg=assistant.msg
        answer=msg.content
        ready = grade(answer,"0")[1]=="parsed" if scalar_stop else boxed(answer) is not None
        if ready or user.terminated or (user.msgs and "CAMEL_TASK_DONE" in user.msg.content):
            break
    return answer

class UpstreamLLM(RunnableLambda):
    """Transport for the LangChain interfaces used by the upstream prompts."""
    def __init__(self,temp=0.2):
        self.temp=temp
        def invoke(prompt):
            data=request([{"role":"user","content":prompt.to_string()}],temp)
            return AIMessage(content=data["choices"][0]["message"]["content"])
        super().__init__(invoke)
    def with_structured_output(self,schema):
        def invoke(prompt):
            fn={"name":schema["title"].replace(" ","_"),"description":schema.get("description",""),
                "parameters":{k:v for k,v in schema.items() if k in ("type","properties","required")}}
            text=prompt.to_string()
            expected=reflection_size.get()
            if expected is not None:
                fn=copy.deepcopy(fn)
                fn["parameters"]["properties"]["Adjustments"]["minItems"]=expected
                fn["parameters"]["properties"]["Adjustments"]["maxItems"]=expected
                text+=f"\nReturn exactly {expected} Adjustments, one per listed flaw, in order."
            extra={"tools":[{"type":"function","function":fn}],
                   "tool_choice":{"type":"function","function":{"name":fn["name"]}}}
            for attempt in range(3):
                data=request([{"role":"user","content":text}],self.temp,extra)
                msg=data["choices"][0]["message"]
                try:
                    obj=json.loads(msg["tool_calls"][0]["function"]["arguments"])
                    jsonschema.validate(obj,fn["parameters"])
                    return obj
                except (KeyError, IndexError, TypeError, ValueError, jsonschema.ValidationError) as exc:
                    if attempt==2:
                        raise InvalidWorkflow("Structured response failed its schema") from exc
                    text+="\nReturn the complete tool arguments with all required fields. Schema: "+json.dumps(fn["parameters"])
        return RunnableLambda(invoke)

def parallel(fn,items):
    with ThreadPoolExecutor(max_workers=12) as pool:
        return list(pool.map(fn,items))

def bounded_reflection(original):
    def reflect(llm, log, team, evaluation, best):
        if not evaluation:
            return []
        token=reflection_size.set(len(evaluation))
        try:
            return original(llm,log,team,evaluation,best)
        finally:
            reflection_size.reset(token)
    return reflect

def swarm_search(meter,rep,train,out):
    import pso
    from role import Team
    from prompt.feedback_give import give_feedback
    from prompt.feedback_summarize import summarize_feedback
    model=UpstreamLLM()
    particles=[]
    best=None
    best_fitness=-1
    for i,temp in enumerate((0.2,0.6)):
        with calls(meter,f"swarm/{rep}/init/{i}","search"):
            team=Team(model,logger)
            team.init(UpstreamLLM(temp))
            code=pso.get_forward(model,logger,team.to_str(),team.workflow)
            particles.append(pso.Particle((team,code),logger,model))
    for gen in range(2):
        for i,p in enumerate(particles):
            team,code=p.position
            ident=f"swarm/{rep}/gen-{gen}/p-{i}"
            try:
                program=parse(code,{x.name for x in team.roles})
                error=None
            except InvalidWorkflow as e:
                program,error=None,str(e)
            def one(t):
                start=time.monotonic()
                tw=team.deepcopy()
                tw.reset_task(TASK+"\n\n"+t["question"])
                answer=""
                problem=error
                with calls(meter,ident+"/"+t["id"],"search"):
                    try:
                        if program:
                            answer=execute(program,tw)
                    except Truncated:
                        problem="length"
                    row=result_row(rep,"search",t,answer,start,f"g{gen}p{i}",problem)
                    feedback=None
                    if gen==0 and program and not row["score"]:
                        feedback=give_feedback(model,logger,t["question"],tw.patch_result_and_workflow(),
                                               "Correct development answer: "+t["answer"])
                    save(out/"rows"/f"{rep}-g{gen}p{i}-{t['id']}.json",row)
                    return row["score"],feedback
            samples=parallel(one,train)
            p.fitness=sum(score for score,_ in samples)/len(train)
            if p.fitness>=p.best_fitness:
                p.best_position=team.save_into_dict(),code
                p.best_fitness=p.fitness
            if program and p.fitness>=best_fitness:
                best=(team.save_into_dict(),code)
                best_fitness=p.fitness
            save(out/f"candidate-{rep}-{gen}-{i}.json",dict(team=team.save_into_dict(),code=code,
                 correct=sum(x[0] for x in samples),count=len(train),error=error))
            if gen==0:
                fb=[x for _,x in samples if x]
                feedback="\n".join(f"**Feedback {k+1}:**\n{x}\n" for k,x in enumerate(fb))
                with calls(meter,ident+"/summary","search"):
                    p.evaluation=summarize_feedback(model,logger,error or feedback,json.dumps(team.save_into_dict(),indent=4))
        if gen==0:
            global_best,_=pso.update_global_best(particles,None,0.0)
            for i,p in enumerate(particles):
                with calls(meter,f"swarm/{rep}/bounded-update/{i}","search"):
                    if p.evaluation:
                        p.update_velocity(global_best)
                    else:
                        p.velocity=[]
                with calls(meter,f"swarm/{rep}/position/{i}","search"):
                    p.update_position()
    selection={"position":best,"fitness":best_fitness}
    save(out/f"selection-{rep}.json",selection)
    return selection

def main(method,out,pilot,scalar_stop=False):
    meter=Meter(out,method)
    train=PLAN["search"]+PLAN["confirmation"]
    test=PLAN["test"]
    if pilot:
        train=[dict(id="pilot-train",question="What is three times seven?",answer="21")]
        test=[dict(id="pilot-test",question="What is two times seven?",answer="14")]
    if method=="swarm":
        sys.path.insert(0,os.environ["SWARM_SOURCE"])
        import prompt.base
        prompt.base.TASK_MINI=TASK
        from role import Team
        import pso
        pso.reflect_from_global_best=bounded_reflection(pso.reflect_from_global_best)
        pso.reflect_from_personal_best=bounded_reflection(pso.reflect_from_personal_best)
    for rep in range(1 if pilot else PLAN["replicates"]):
        if method=="swarm":
            selection=swarm_search(meter,rep,train,out)
            if selection["position"]:
                info,code=selection["position"]
                team=Team(UpstreamLLM(),logger)
                team.update(info)
                program=parse(code,{x.name for x in team.roles})
        def one(t):
            start=time.monotonic()
            error=None
            answer=""
            with calls(meter,f"{method}/{rep}/test/{t['id']}","test"):
                try:
                    if method=="camel":
                        answer=camel_answer(t["question"],scalar_stop)
                    elif selection["position"]:
                        tw=team.deepcopy()
                        tw.reset_task(TASK+"\n\n"+t["question"])
                        answer=execute(program,tw)
                    else:
                        error="no feasible team"
                except Truncated:
                    error="length"
            save(out/"rows"/f"{rep}-test-{t['id']}.json",result_row(rep,"test",t,answer,start,method,error))
        parallel(one,test)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("method",choices=["camel","swarm"])
    parser.add_argument("directory",type=Path)
    parser.add_argument("--pilot",action="store_true")
    parser.add_argument("--scalar-stop",action="store_true")
    a=parser.parse_args()
    main(a.method,a.directory,a.pilot,a.scalar_stop)
