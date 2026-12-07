import os,tempfile
import re,html,json,sys
S=os.environ.get('SHOT_DIR') or os.path.join(tempfile.gettempdir(),'soloco-shots')  # 截图和中间文件目录，可用 SHOT_DIR 指定
os.makedirs(S+'/demo',exist_ok=True)
src=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','..','..','设计稿','Board.dc.html'),encoding='utf-8').read()
m=re.search(r'data-props="([^"]*)"',src)
props=json.loads(html.unescape(m.group(1)))
for sc in ['normal','empty','done','crowded']:
  for w in [1920,1440,1280,1024,768]:
    for v in ['mixed','project']:
      p=json.loads(json.dumps(props)); p['scenario']['default']=sc; p['width']['default']=w; p['view']['default']=v
      out=src.replace(m.group(0),'data-props="'+html.escape(json.dumps(p,ensure_ascii=False),quote=True)+'"')
      open(f'{S}/demo/{sc}-{w}-{v}.html','w',encoding='utf-8').write(out)
