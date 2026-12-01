"""Serialize course stages for a capacity-limited team server, using the frozen run_full worker."""
import argparse
from datetime import datetime,timezone
import os
from pathlib import Path
import subprocess
import sys

from filelock import FileLock
from run_full import ARMS,DATASETS,DEFAULT_OUT,ROOT,read,write

STAGE_RUNNER = Path(__file__).with_name("resume_stage.py")


def run(out):
    out.mkdir(parents=True,exist_ok=True)
    (out/"logs").mkdir(exist_ok=True)
    with FileLock(str(out/"queue.lock"), timeout=0):
        def call(ds,stage):
            state={"dataset":ds,"stage":stage,"started_utc":datetime.now(timezone.utc).isoformat(),"status":"running"}
            write(out/"queue_state.json",state)
            print(ds,stage,"starting or verifying completed output",flush=True)
            argv = [sys.executable,"-u",str(STAGE_RUNNER),"--output",str(out),"--worker",ds,stage]
            try:
                with (out/"logs"/f"{ds}-{stage}.log").open("a",encoding="utf8") as log:
                    with subprocess.Popen(argv,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                          text=True,encoding="utf8",errors="replace",
                                          env={**os.environ,"PYTHONIOENCODING":"utf-8"}) as child:
                        try:
                            for line in child.stdout:
                                log.write(line)
                                log.flush()
                                print(line,end="",flush=True)
                        except KeyboardInterrupt:
                            child.terminate()
                            raise
                        code=child.wait()
            except KeyboardInterrupt:
                write(out/"queue_state.json",dict(state,status="paused"))
                raise
            if code:
                write(out/"queue_state.json",dict(state,status="failed",exit_code=code))
                raise RuntimeError(f"{ds}/{stage} exited {code}. See {out/'logs'}.")
            print(ds,stage,"verified",flush=True)

        for ds in DATASETS:
            for stage in ("prepare","shared_init",*ARMS,"freeze"):
                call(ds,stage)
            sources=dict.fromkeys(read(out/ds/"freeze.json")["sources"].values())
            for source in sources:
                call(ds,"test-"+source)
            call(ds,"finish")
        from report_full import report
        report(out,ROOT/"results"/out.name.replace("-","_"))
        write(out/"queue_state.json",{"status":"completed","ended_utc":datetime.now(timezone.utc).isoformat()})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=DEFAULT_OUT)
    parser.add_argument("--verify-only",action="store_true",help="Rebuild the paused development prefix without accessing the API")
    args=parser.parse_args()
    out=args.output.resolve()
    if args.verify_only:
        with FileLock(str(out/"queue.lock"),timeout=0):
            state=read(out/"queue_state.json")
            if state.get("stage") not in ("shared_init",*ARMS) or state["status"]=="completed":
                parser.exit(message="The queue has no development checkpoint to replay. Use --status in the launcher.\n")
            from resume_stage import run_stage
            run_stage(out,state["dataset"],state["stage"],offline=True)
    else:
        run(out)
