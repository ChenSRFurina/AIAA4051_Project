"""Full six-condition reproduction on the team API. Run from the repository root."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
ARMS = ("N", "I", "B", "C", "C2b", "C2c")
DATASETS = ("searchqa", "hotpotqa")
ARCHIVE = ROOT/"results/20261110/protocols/protocol-067f9db47e18"
REFERENCE = ROOT/"results/final_project"
DEFAULT_OUT = ROOT/"api/runs/team-qwen-original-20261130"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(path)


def seal(path, data):
    if path.exists():
        if read(path)!=data:
            raise ValueError(f"Experiment provenance changed: {path}")
    else:
        write(path,data)


def dataset_runtime(ds):
    # Each dataset runs in its own Python interpreter, as the original course
    # HotpotQA and SearchQA runs pinned different trainer snapshots.
    base=ARCHIVE if ds=="searchqa" else ROOT
    sys.path[:0]=[str(base/"Baseline"),str(base/"Explore"),str(ROOT/"Explore")]
    from dotenv import load_dotenv
    from baseline.config import load_config
    from baseline.data import load_data
    from baseline.io import digest
    from baseline.trainer import tree_fingerprint
    load_dotenv(ROOT/".env",override=False,interpolate=False)
    cfg_file=ROOT/"Baseline/configs"/("searchqa_api.json" if ds=="searchqa" else "hotpotqa_course_api.json")
    spec=read(cfg_file)
    spec["model"]["api_key_env"]="OPENAI_API_KEY"
    spec["model"]["tokenizer_path"]=str((ROOT/spec["model"]["tokenizer_path"]).resolve())
    spec["gpu_ledger_path"]=str((ROOT/"Baseline"/spec["gpu_ledger_path"]).resolve())
    # The archived loader otherwise resolves paths relative to its snapshot.
    with tempfile.TemporaryDirectory() as tmp:
        concrete=Path(tmp)/"config.json"
        write(concrete,spec)
        config=load_config(concrete)
    data=ROOT/"Baseline/data/prepared"/("searchqa" if ds=="searchqa" else "hotpotqa_course")
    splits,manifest=load_data(data,ds)
    published=read(REFERENCE/"protocols.json")
    original=published[ds+"_config"]
    changed={"backend","model","gpu_ledger_path"}
    if {k:v for k,v in original.items() if k not in changed}!={k:v for k,v in config.items() if k not in changed}:
        raise ValueError("An experimental setting outside the model deployment changed")
    if config["backend"]!="api" or config["model"]["id"]!="qwen3.5-9b":
        raise ValueError("Invalid team API model")
    if config["model"]["base_url"]!=os.environ["OPENAI_BASE_URL"]:
        raise ValueError("The configured endpoint differs from the project environment")
    if tree_fingerprint()!=read(REFERENCE/"protocols.json")[ds]["code_hash" if ds=="searchqa" else "protocol_hash"]:
        raise ValueError("Original trainer fingerprint mismatch")
    golden=read(REFERENCE/"fixed_ids.json")[ds]
    if any([i["id"] for i in splits[s]]!=golden[s] for s in golden):
        raise ValueError("Fixed ID lists differ")
    return config,data,splits,manifest


def worker(ds, stage, output):
    config,data,splits,manifest=dataset_runtime(ds)
    from baseline.io import digest,read_jsonl
    from baseline.protocol import artifact_hashes,freeze_design,check_design
    from baseline.trainer import CourseTrainer,tree_fingerprint
    from baseline.budget import Budget,TokenCounter
    from baseline.client import ChatClient
    from baseline.evaluation import run_qa,qa_prompts
    from explore.feedback import ContrastiveFeedback
    from explore_v2.feedback import DiagnosticFeedback
    from explore_c2c import ClueFeedback
    from part3_analysis import checked_rows,checkpoint_data,choose_checkpoint
    root=output/ds
    init=root/"shared_init"
    counter=TokenCounter(config["model"]["tokenizer_path"])
    signature=dict(config_hash=digest(config),code_hash=tree_fingerprint(),data_hash=digest(manifest),tokenizer_hash=counter.identity)
    method_files=list((ROOT/"Explore/explore_v2").glob("*.py"))+[ROOT/"Explore/explore_c2c.py"]
    fixed_methods=read(ROOT/"results/20261123/design.json")["files"]
    if any(digest(f.read_bytes())!=fixed_methods[f.relative_to(ROOT).as_posix()] for f in method_files):
        raise ValueError("Explore implementation differs from the original")
    policy={"model":config["model"],"settings":signature,"conditions":list(ARMS),"config":config,
            "driver_sha256":digest(SCRIPT.read_text(encoding="utf8")),
            "ids":{s:[i["id"] for i in rr] for s,rr in splits.items()},
            "protocol":"original local prompt templates, train-only feedback, unchanged development budgets, population and survivor selection; fresh team observations",
            "matched":"last full checkpoint within minimum B/C logical call and generation-token ceilings; identical matched test prompts may reuse a recorded observation",
            "parallelism":"one request at a time per condition; independent jobs may overlap on the team service",
            "test_exposure":"historically evaluated ID sets, new model rerun"}
    if stage=="prepare":
        seal(root/"policy.json",policy)
        if ds=="hotpotqa":
            from run_hotpotqa_course import preflight
            seal(root/"preflight.json",preflight(config,splits))
        return
    if read(root/"policy.json")!=policy:
        raise ValueError("Frozen design changed")
    if stage in ("shared_init",*ARMS):
        dest=root/stage
        summary_file=dest/"summary.json"
        expected={"shared_init":"shared_initialization_complete","N":"static_complete","I":"static_complete"}.get(stage,"completed")
        if not summary_file.exists():
            feedback=None
            factories={"C":ContrastiveFeedback,"C2b":DiagnosticFeedback,"C2c":ClueFeedback}
            if stage in factories:
                feedback=factories[stage](ds,policy["ids"]["train"],dest,config)
            if stage=="C":
                design=root/"feedback_design.json"
                if not design.exists():
                    freeze_design(root/"B",design,config)
                check_design(design,config)
            trainer=CourseTrainer(config,data,dest,condition="shared_initialization" if stage=="shared_init" else stage,feedback=feedback)
            trainer.data.pop("test")
            # Only the operator text template uses this copy. The HTTP client
            # retains backend=api and the hosted credential, schema and accounting.
            trainer.operators.config=dict(config,backend="local")
            if stage=="shared_init":
                trainer.initialize()
            elif stage in ("N","I"):
                trainer.static()
            else:
                trainer.train_course(init)
        summary=read(summary_file)
        if summary["status"]!=expected or any(summary[k]!=v for k,v in signature.items()):
            raise ValueError(f"Incomplete or incompatible stage: {stage}, {summary['status']}")
        if stage in ARMS:
            if summary["dev"]["n"]!=len(splits["dev"]) or summary["dev"]["infrastructure_errors"]:
                raise ValueError("Incomplete validation")
            if stage not in ("N","I"):
                if summary["completed_rounds"]!=3 or read(dest/"shared_initialization.json")["population_hash"]!=digest(read(init/"population.json")):
                    raise ValueError("Invalid rounds/shared initialization")
        print(ds,stage,summary["status"],summary.get("dev",{}).get("correct"),flush=True)
        return

    lock=root/"freeze.json"
    if stage=="freeze":
        runs={a:root/a for a in ARMS}
        skills={a:(p/"best_skill.md").read_text(encoding="utf8") for a,p in runs.items()}
        histories={a:checkpoint_data(runs[a],init) for a in ("B","C")}
        costs=[read(runs[a]/"summary.json")["cost"] for a in histories]
        caps={k:min(c[k] for c in costs) for k in ("calls","generated_tokens")}
        matched={a:choose_checkpoint(h[0],caps["calls"],caps["generated_tokens"]) for a,h in histories.items()}
        for a,cp in matched.items():
            skills["matched_"+a]=histories[a][1][cp["best_id"]]["content"]
        sources={}
        for a,skill in skills.items():
            old=next((k for k in sources if skills[k]==skill),None)
            # Preserve independent primary observations and all six independent
            # course HotpotQA tests; SearchQA extensions follow its prior reuse policy.
            alias=a.startswith("matched_") or (ds=="searchqa" and a in ("C2b","C2c"))
            sources[a]=sources.get(old,a) if alias and old else a
        record={"policy":digest(policy),"signature":signature,"artifacts":{a:artifact_hashes(p) for a,p in runs.items()},
                "skills":skills,"sources":sources,"matched":matched,"caps":caps}
        seal(lock,dict(record,freeze_id=digest(record)))
        return

    frozen=read(lock)
    if frozen["policy"]!=digest(policy) or frozen["freeze_id"]!=digest({k:v for k,v in frozen.items() if k!="freeze_id"}):
        raise ValueError("Invalid test freeze")
    if stage=="finish":
        results={}
        for a,source in frozen["sources"].items():
            dest=root/"test"/source
            obs=read(dest/"outputs.json")
            results[a]={"source":source,"metrics":checked_rows(obs,ds),
                        "physical_calls":Budget(dest/"ledger.jsonl",config["budget"]).totals()["physical_calls"] if a==source else 0}
        write(root/"completed.json",{"freeze_id":frozen["freeze_id"],"results":results})
        return
    arm=stage.removeprefix("test-")
    if not stage.startswith("test-") or frozen["sources"].get(arm)!=arm:
        raise ValueError("Unexpected test source")
    base_arm=arm.removeprefix("matched_")
    if artifact_hashes(root/base_arm)!=frozen["artifacts"][base_arm]:
        raise ValueError("Development artifacts changed after freeze")
    skill=frozen["skills"][arm]
    dest=root/"test"/arm
    budget=Budget(dest/"ledger.jsonl",config["budget"])
    client=ChatClient(config,budget,counter,dest/"calls.jsonl")
    rows=[]
    for q in splits["test"]:
        file=dest/"predictions"/q["id"]/"result.json"
        r=read(file) if file.exists() else None
        if r is None or r["error"]:
            r=run_qa(client,q,skill,split="test",round_no=-1,seed=config["seed"],condition=arm,out_dir=dest)
        if (r["id"],r["skill_hash"],r["condition"],r["gold_answers"],r["visible_context_hash"])!=(
                q["id"],digest(skill),arm,q["answers"],digest(qa_prompts(q,skill,config=config,counter=counter)[2])):
            raise ValueError("Mismatched frozen prediction")
        rows.append(r)
    metrics=checked_rows(rows,ds)
    write(dest/"outputs.json",rows)
    print(ds,stage,metrics["correct"],"/",metrics["n"],flush=True)


def orchestrate(output):
    # Per-stage subprocesses isolate the two pinned protocol versions and keep
    # their budgets/logs separate. Dependency ordering is independent of scores.
    with ThreadPoolExecutor(max_workers=4) as pool:
        def call(ds,stage):
            logs=output/"logs"
            logs.mkdir(parents=True,exist_ok=True)
            with (logs/f"{ds}-{stage}.log").open("a",encoding="utf8") as f:
                argv=[sys.executable,"-u",str(SCRIPT),"--output",str(output),"--worker",ds,stage]
                result=subprocess.run(argv,cwd=ROOT,stdout=f,stderr=subprocess.STDOUT)
            if result.returncode:
                raise RuntimeError(f"{ds}/{stage} failed; see {logs}/{ds}-{stage}.log")
            print(ds,stage,"verified",flush=True)
        def per_dataset(ds):
            call(ds,"prepare")
            first={s:pool.submit(call,ds,s) for s in ("shared_init","N","I")}
            first["shared_init"].result()
            evolved={s:pool.submit(call,ds,s) for s in ("B","C2b","C2c")}
            evolved["B"].result()
            c=pool.submit(call,ds,"C")
            for future in [*first.values(),*evolved.values(),c]:
                future.result()
            call(ds,"freeze")
            sources=dict.fromkeys(read(output/ds/"freeze.json")["sources"].values())
            waits=[pool.submit(call,ds,"test-"+s) for s in sources]
            for future in waits:
                future.result()
            call(ds,"finish")
        with ThreadPoolExecutor(max_workers=2) as datasets:
            tasks=[datasets.submit(per_dataset,ds) for ds in DATASETS]
            for task in tasks:
                task.result()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=DEFAULT_OUT)
    parser.add_argument("--worker",nargs=2,metavar=("DATASET","STAGE"),help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:
        worker(*args.worker,args.output.resolve())
    else:
        from filelock import FileLock
        target=args.output.resolve()
        target.mkdir(parents=True,exist_ok=True)
        with FileLock(str(target/"queue.lock"),timeout=0):
            orchestrate(target)
