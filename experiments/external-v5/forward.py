"""Interpret the straight-line team.call language used in the upstream example."""
import ast

class InvalidWorkflow(ValueError):
    pass

def parse(code, roles):
    try:
        module = ast.parse(code)
    except SyntaxError as e:
        raise InvalidWorkflow("Invalid Python syntax") from e
    if len(module.body)!=1 or not isinstance(module.body[0],ast.FunctionDef):
        raise InvalidWorkflow("Expected one forward function")
    fn = module.body[0]
    if fn.name!="forward" or [x.arg for x in fn.args.args]!=["team"] or fn.decorator_list:
        raise InvalidWorkflow("Expected forward(team)")
    steps, names = [], set()
    for stmt in fn.body[:-1]:
        if isinstance(stmt,ast.Expr) and isinstance(stmt.value,ast.Constant) and isinstance(stmt.value.value,str):
            continue
        if not isinstance(stmt,ast.Assign) or len(stmt.targets)!=1 or not isinstance(stmt.targets[0],ast.Name):
            raise InvalidWorkflow("Unsupported workflow statement")
        call = stmt.value
        if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute) and call.func.attr=="call"
                and isinstance(call.func.value,ast.Name) and call.func.value.id=="team"):
            raise InvalidWorkflow("Expected team.call")
        keys = ["required_role","inputs","output"]
        args = dict(zip(keys,call.args))
        for kw in call.keywords:
            key = "required_role" if kw.arg=="role_name" else kw.arg
            if key not in keys or key in args:
                raise InvalidWorkflow("Unsupported keyword")
            args[key]=kw.value
        if len(call.args)>3 or set(args)!=set(keys):
            raise InvalidWorkflow("Invalid call arguments")
        role,inputs,output=(args[k] for k in keys)
        if not (isinstance(role,ast.Constant) and role.value in roles and isinstance(inputs,ast.List)
                and isinstance(output,ast.Constant) and isinstance(output.value,str)):
            raise InvalidWorkflow("Unknown role or invalid inputs")
        if any(not isinstance(x,ast.Name) or x.id not in names for x in inputs.elts):
            raise InvalidWorkflow("Unknown predecessor")
        name=stmt.targets[0].id
        steps.append((name,role.value,[x.id for x in inputs.elts],output.value))
        names.add(name)
    ret=fn.body[-1]
    if not (1<=len(steps)<=12 and isinstance(ret,ast.Return) and isinstance(ret.value,ast.Name) and ret.value.id in names):
        raise InvalidWorkflow("Expected 1 to 12 calls and a returned role response")
    return steps,ret.value.id

def execute(program,team):
    values={}
    steps,result=program
    for name,role,inputs,output in steps:
        values[name]=team.call(role,[values[k] for k in inputs],output)
    return values[result]
