import os,tempfile
import json,subprocess,concurrent.futures as cf
S=os.environ.get('SHOT_DIR') or os.path.join(tempfile.gettempdir(),'soloco-shots')  # 截图和中间文件目录，可用 SHOT_DIR 指定
tags=sorted(json.load(open(S+'/shots/meta.json')))
def run(t): return subprocess.run(['python3',os.path.join(os.path.dirname(os.path.abspath(__file__)),'compare.py'),t],capture_output=True,text=True,cwd=S).stdout.strip()
with cf.ThreadPoolExecutor(8) as ex:
  for out in ex.map(run,tags): print(out,flush=True)
