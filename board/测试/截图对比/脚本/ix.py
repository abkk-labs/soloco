import os,tempfile
import subprocess,os,sys,concurrent.futures as cf
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))); import pngio
S=os.environ.get('SHOT_DIR') or os.path.join(tempfile.gettempdir(),'soloco-shots')  # 截图和中间文件目录，可用 SHOT_DIR 指定
CH='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
ACT='''<script>addEventListener("load",function(){setTimeout(function(){
function vis(t){return [].slice.call(document.querySelectorAll("button")).filter(function(b){return b.offsetParent!==null&&b.textContent.replace(/\\s/g,"").indexOf(t)===0})[0]}
var steps=%s;var i=0;(function go(){if(i>=steps.length){document.documentElement.setAttribute("data-done","1");return}var b=vis(steps[i++]);if(b)b.click();else document.documentElement.setAttribute("data-miss",steps[i-1]);setTimeout(go,300)})();
},4000)})</script>'''
CASES={'proj-Meadow':['Meadow'],'range-7d':['最近7天'],'range-today':['今天'],'expand':['还有'],'proj-Driftwood-expand-err':['Driftwood','还有'],'view-proj-Summit':['按项目','Summit']}
def run(sc,w,name,steps):
  import json
  tag=f'{sc}-{w}-{name}'
  d=open(f'{S}/demo/{sc}-{w}-mixed.html',encoding='utf-8').read().replace('</head>',ACT%json.dumps(steps,ensure_ascii=False)+'</head>')
  g=open(f'{S}/gen/{sc}.html',encoding='utf-8').read().replace('</body>',ACT%json.dumps(steps,ensure_ascii=False)+'</body>')
  open(f'{S}/ix/{tag}-d.html','w').write(d); open(f'{S}/ix/{tag}-g.html','w').write(g)
  H=4200
  for k,ww in (('d',w+16),('g',w)):
    ud=f'{S}/ud/ix{tag}{k}'
    subprocess.run([CH,'--headless','--disable-gpu','--hide-scrollbars','--force-device-scale-factor=1',f'--user-data-dir={ud}','--virtual-time-budget=25000',f'--window-size={ww},{H}',f'--screenshot={S}/ix/{tag}-{k}.png',f'http://localhost:8790/ix/{tag}-{k}.html'],capture_output=True)
  a=pngio.crop(pngio.read(f'{S}/ix/{tag}-d.png'),8,8,w,H-16); b=pngio.crop(pngio.read(f'{S}/ix/{tag}-g.png'),0,0,w,H-16)
  n=0;rows=set()
  for i in range(0,len(a[2]),3):
    if max(abs(a[2][i+j]-b[2][i+j]) for j in range(3))>24: n+=1; rows.add(i//3//w)
  rs=sorted(rows); bands=[]
  for r in rs:
    if bands and r<=bands[-1][1]+3: bands[-1][1]=r
    else: bands.append([r,r])
  return tag,n,bands[:8]
jobs=[('crowded',1280,k,v) for k,v in CASES.items()]+[('crowded',1024,'expand',['还有']),('crowded',768,'expand',['还有']),('normal',1280,'range-7d',['最近7天']),('normal',1280,'range-today',['今天']),('done',1280,'range-7d',['最近7天'])]
with cf.ThreadPoolExecutor(6) as ex:
  for r in ex.map(lambda j:run(*j),jobs): print(*r,flush=True)
