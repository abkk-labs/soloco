#!/usr/bin/env python3
"""SoloCo 进度看板 · 本地小服务：每次打开都现读最新的状态卡，页面开着时自动刷新。

只读：不修改任何状态卡，也不保存数据。只用 Python 标准库。
用法：
    python3 board/serve.py                 启动，访问 http://127.0.0.1:8787/
    python3 board/serve.py --port 9000     换端口
    python3 board/serve.py --open          启动后用浏览器打开
    python3 board/serve.py --config <路径>  指定配置文件（同 build.py；默认先读 config.local.json，没有就读 config.json）
按 Ctrl+C 退出。

接口：
    GET /             看板页面（每次请求都重读配置文件和全部状态卡）
    GET /fingerprint  状态卡指纹（纯文本）；页面每 30 秒问一次，变了才重新加载
    GET /?card=…      看板页面，加载后自动打开这张卡的详情面板（卡片链接就指向这里，
                      所以 Cmd / 中键点卡片会在新标签页打开看板并直接弹出面板）
    GET /detail?path=…  详情面板要的数据（JSON）：解析好的字段、卡住原因、格式错误、正文、
                      同目录文件名和修改时间（不含内容）。只放行 config 里项目目录下、文件名为
                      状态.md 的文件；路径先规范化（解析 .. 和符号链接）再判断，其余一律 404

安全：只监听 127.0.0.1；Host 头不是 127.0.0.1 / localhost 的请求一律拒绝（防 DNS 重绑定）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
import re
import sys
import threading
import unicodedata
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

HOST = "127.0.0.1"
DEFAULT_PORT = 8787
POLL_MS = 30000
SCROLL_KEY = "soloco-board-scroll"

# 页尾追加的脚本：前台时每 30 秒问一次指纹，变了先记下滚动位置再重新加载；后台标签页不问，切回前台时立刻问一次。
# 三项选择由 build.py 原有脚本用 localStorage 记住，重新加载后照旧。
LIVE_SCRIPT = """(function(){var FP='__FP__',K='__SK__',busy=false;
try{var y=sessionStorage.getItem(K);if(y!==null){sessionStorage.removeItem(K);window.scrollTo(0,parseInt(y,10)||0);}}catch(e){}
function check(){if(document.hidden||busy)return;busy=true;
fetch('/fingerprint',{cache:'no-store'}).then(function(r){return r.ok?r.text():null;}).then(function(t){busy=false;
if(t&&t.trim()!==FP){try{sessionStorage.setItem(K,String(Math.round(window.scrollY||0)));}catch(e){}location.reload();}
}).catch(function(){busy=false;});}
setInterval(check,__MS__);
document.addEventListener('visibilitychange',function(){if(!document.hidden)check();});})();"""


# ---------------------------------------------------------------- 卡片详情面板（只在服务模式下注入）
# 视觉照抄卡片详情面板设计稿（DetailDemo.dc.html，右侧抽屉，设计稿不进仓库）；随宽度变化的部分用 class + @media，断点与看板一致。
PANEL_CSS = """
.dp{position:fixed;inset:0;z-index:2147483000;font:13px/1.45 -apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC','Helvetica Neue',sans-serif;color:var(--fg);-webkit-font-smoothing:antialiased;text-align:left}
.dp[hidden]{display:none!important}
.dp-sc{position:absolute;inset:0;background:rgba(0,0,0,0);transition:background .16s ease}
.dp-dr{position:absolute;top:0;right:0;bottom:0;width:100%;background:var(--card);box-shadow:var(--sh-hover);display:flex;flex-direction:column;transform:translateX(16px);opacity:0;transition:transform .18s cubic-bezier(.2,.8,.2,1),opacity .14s ease}
.dp.on .dp-dr{transform:none;opacity:1}.dp.on .dp-sc{background:var(--scrim)}
.dp.now .dp-dr,.dp.now .dp-sc{transition:none}
.dp-px{padding-left:24px;padding-right:24px}
.dp-bd>*{flex-shrink:0}
.dp-fg{grid-template-columns:repeat(2,minmax(0,1fr))}
@media (min-width:520px){.dp-fg{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media (max-width:899.98px){.dp.on .dp-sc{background:rgba(0,0,0,0)}}
@media (min-width:900px){.dp-dr{width:480px}.dp-px{padding-left:20px;padding-right:20px}.dp-fg{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (min-width:1180px){.dp-dr{width:40%}.dp-px{padding-left:24px;padding-right:24px}}
@media (min-width:1299px){.dp-fg{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media (min-width:1600px){.dp-dr{width:640px}}
@media (prefers-reduced-motion:reduce){.dp-dr{transform:none!important}}
.dp-x:hover{background:var(--press1)!important}.dp-x:active{background:var(--press2)!important}
.dp-tb:hover{background:var(--blue-a)!important}.dp-a:hover{text-decoration:underline!important}
.dp button:focus-visible,.dp a:focus-visible{outline:none;box-shadow:0 0 0 3px var(--focus)!important}
"""

# 面板脚本：拦截看板上指向 /?card=… 的普通点击（含回车），在右侧打开面板，地址栏不变；Cmd / Ctrl / Shift / Alt / 中键点击不拦截，
# 浏览器照常在新标签页打开 /?card=…，页面加载后按参数自动打开面板（B17）。关面板时去掉地址栏里的 card 参数，免得刷新又弹出。
# 所有数据都用 textContent 插入，不拼 HTML；链接只认 http(s)（Q8、Q11）。打开哪张卡记在 sessionStorage，自动刷新后重开（Q5、Q6）。
PANEL_SCRIPT = r"""(function(){
var CARDS=__CARDS__,PI=__PI__,DK='soloco-board-detail',SK='__SK__';
var MONO="ui-monospace,'SF Mono',Menlo,monospace";
var RI=__RI__;
var ICON={'待开始':['#8e8e93','0%','dashed'],'进行中':['var(--blue)','50%','solid'],'等你决定':['var(--orange)','100%','solid'],'返工中':['var(--red)','25%','solid'],'已完成':['var(--green)','100%','solid']};
var SZN={'小':1,'中':2,'大':3};
var TB='appearance:none;border:0;background:transparent;border-radius:6px;padding:5px 6px;font:inherit;font-size:12px;font-weight:500;color:var(--blue);cursor:pointer;';
var auto=false;try{auto=sessionStorage.getItem(SK)!==null;}catch(e){}
var reduce=!!(window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches);
function h(tag,style,kids,attrs){var e=document.createElement(tag);if(style)e.setAttribute('style',style);
  if(attrs)for(var k in attrs){if(k==='text')e.textContent=attrs[k];else if(k==='cls')e.className=attrs[k];else if(k==='on')e.addEventListener('click',attrs[k]);else e.setAttribute(k,attrs[k]);}
  (kids||[]).forEach(function(c){if(c===null||c===undefined||c===false)return;e.appendChild(typeof c==='string'?document.createTextNode(c):c);});return e;}
function ini(s){var c=(s||'?').trim().charAt(0)||'?';return /[a-z]/i.test(c)?c.toUpperCase():c;}
function piOf(p){return Object.prototype.hasOwnProperty.call(PI,p)?PI[p]:ini(p);}

var board=document.body.querySelector(':scope > div');
var root=h('div',null,[],{cls:'dp',hidden:''});
var scrim=h('div',null,[],{cls:'dp-sc'});
var dr=h('div',null,[],{cls:'dp-dr',role:'dialog','aria-modal':'true'});
root.appendChild(scrim);root.appendChild(dr);document.body.appendChild(root);
scrim.addEventListener('click',function(){close();});
var st=null,seq=0,t150=0,tCopy=0,ctl=null;

function save(){if(!st)return;try{sessionStorage.setItem(DK,JSON.stringify({path:st.path,scroll:st.body?Math.round(st.body.scrollTop):0}));}catch(e){}}
function head(p,n,updated){
  var pi=piOf(p);
  var x=h('button','appearance:none;border:0;background:transparent;width:28px;height:28px;border-radius:6px;position:relative;cursor:pointer;flex:none;',[
    h('span','position:absolute;left:8px;top:13px;width:12px;height:1.5px;border-radius:1px;background:var(--fg2);transform:rotate(45deg);'),
    h('span','position:absolute;left:8px;top:13px;width:12px;height:1.5px;border-radius:1px;background:var(--fg2);transform:rotate(-45deg);')],
    {cls:'dp-x',type:'button','aria-label':'关闭',title:'关闭（Esc）',on:function(){close();}});
  st.closeBtn=x;
  return h('div','flex:none;padding-top:14px;padding-bottom:14px;border-bottom:1px solid var(--sep);display:flex;flex-direction:column;gap:8px;',[
    h('div','display:flex;align-items:center;gap:8px;min-height:28px;',[
      h('span','display:inline-flex;align-items:center;gap:6px;min-width:0;font-size:12px;color:var(--fg3);',[
        h('span','width:16px;height:16px;border-radius:4px;background:var(--chip);color:var(--fg2);font-size:10px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;',[pi],pi.length>1?{cls:'pi2'}:null),
        h('span','overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;',[p])],{title:p}),
      h('span','flex:1;'),x]),
    h('h2','margin:0;font-size:15px;line-height:1.4;font-weight:600;overflow-wrap:anywhere;text-wrap:pretty;',[n]),
    updated?h('div','display:flex;align-items:center;gap:6px;font-size:12px;color:var(--blue-t);background:var(--blue-a);border-radius:6px;padding:4px 8px;align-self:flex-start;',[
      h('span','width:6px;height:6px;border-radius:50%;background:var(--blue);'),'内容已更新 · '+updated+' 重新读取']):null],{cls:'dp-px'});
}
function frame(p,n,updated,kids){
  var had=dr.contains(document.activeElement);dr.textContent='';dr.setAttribute('aria-label',n);
  var body=h('div','flex:1;overflow:auto;overscroll-behavior:contain;padding-top:16px;padding-bottom:28px;display:flex;flex-direction:column;gap:20px;',kids,{cls:'dp-px dp-bd'});
  dr.appendChild(head(p,n,updated));dr.appendChild(body);st.body=body;
  if(had)st.closeBtn.focus();  // 内容重画后焦点还留在面板里
}
function skeleton(){var b=function(w,hh,extra){return h('span','width:'+w+';height:'+hh+';border-radius:4px;background:var(--sep);'+(extra||''));};
  return h('div','display:flex;flex-direction:column;gap:10px;',[h('span','width:100%;height:58px;border-radius:10px;background:var(--sep);'),b('96px','12px','margin-top:10px;'),b('92%','10px'),b('84%','10px'),b('88%','10px')]);}
function stateView(kind){
  var gone=kind==='gone';
  var btns=[];
  if(!gone)btns.push(h('button',TB,['重试'],{cls:'dp-tb',type:'button',on:function(){load(st.path,null);}}));
  btns.push(h('button',TB,['关闭面板'],{cls:'dp-tb',type:'button',on:function(){close();}}));
  return h('div','display:flex;flex-direction:column;align-items:flex-start;gap:8px;padding:12px 0;',[
    h('span','width:28px;height:28px;border-radius:50%;background:'+(gone?'#8e8e93':'var(--red)')+';color:#ffffff;font-size:15px;font-weight:700;display:flex;align-items:center;justify-content:center;',[gone?'?':'!']),
    h('div','font-size:15px;font-weight:600;margin-top:4px;',[gone?'这张状态卡已经不在了':'连接不上本地服务']),
    h('div','font-size:13px;line-height:1.6;color:var(--fg2);max-width:440px;text-wrap:pretty;',[gone?'它可能已被删除，或任务文件夹被改名、移走。看板上的这张卡是上次刷新时留下的；关掉面板后，看板会在下次自动刷新时更新。':'看板服务可能已经停止。在终端重新启动服务后点“重试”；或者关掉面板，看板仍能看，只是不会自动刷新。']),
    h('div','display:flex;gap:4px;margin-top:4px;margin-left:-6px;',btns)]);
}
function alertBox(a){
  return h('div','border-radius:10px;background:'+a.bg+';box-shadow:0 0 0 1px '+a.bd+';padding:10px 12px;display:flex;flex-direction:column;gap:6px;',[
    h('div','display:flex;align-items:center;gap:8px;flex-wrap:wrap;',[
      h('span','width:16px;height:16px;border-radius:'+a.ir+';background:'+a.ic+';color:#ffffff;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none;',['!']),
      h('span','font-size:13px;font-weight:600;color:'+a.tc+';',[a.title]),
      h('span','font-size:13px;font-weight:600;color:'+a.sc+';',[a.inline||''])]),
    a.text?h('div','font-size:13px;line-height:1.6;color:'+a.xc+';padding-left:24px;text-wrap:pretty;overflow-wrap:anywhere;',[a.text]):null,
    a.lines?h('div','display:flex;flex-direction:column;gap:4px;padding-left:24px;',a.lines.map(function(t){return h('span','font-size:12px;line-height:1.5;color:var(--red-t);overflow-wrap:anywhere;',[t]);})):null]);
}
var WAIT={title:'等你决定',bg:'var(--ask-bg)',bd:'var(--wait-bd)',ic:'var(--orange)',ir:'50%',tc:'var(--org-h)',sc:'var(--org-h)',xc:'var(--ask-fg)'};
var RED={bg:'var(--red-bg)',bd:'var(--red-bd)',ic:'var(--red)',ir:'4px',tc:'var(--red-h)',sc:'var(--red-t)',xc:''};
function mix(a,b){var o={};for(var k in a)o[k]=a[k];for(var k2 in b)o[k2]=b[k2];return o;}
function cell(o){
  var c=mix({label:'',text:'',fg:'var(--fg)',fw:'500',sub:'',subFg:'#8e8e93',icon:null,title:''},o);
  return h('div','background:var(--card);padding:10px 12px;display:flex;flex-direction:column;gap:4px;min-width:0;',[
    h('span','font-size:11px;color:#8e8e93;',[c.label]),
    h('span','display:flex;align-items:center;gap:6px;font-size:13px;font-weight:'+c.fw+';color:'+c.fg+';min-width:0;',[c.icon,
      h('span','overflow-wrap:anywhere;font-variant-numeric:tabular-nums;',[c.text],c.title?{title:c.title}:null)]),
    c.sub?h('span','font-size:11px;color:'+c.subFg+';font-variant-numeric:tabular-nums;',[c.sub]):null]);
}
function bad(label,value,why){return cell({label:label,text:why==='缺失'?'缺失':value,fg:'var(--red-t)',fw:'600',sub:why==='缺失'?'':why,subFg:'var(--red-t)'});}
function cells(d){
  var f=d.fields,fe=d.fieldErr,out=[];
  if(fe['状态'])out.push(bad('状态',f['状态'],fe['状态']));
  else{var ic=ICON[f['状态']];out.push(cell({label:'状态',text:f['状态'],icon:h('span','width:14px;height:14px;border-radius:50%;border:1.5px '+ic[2]+' '+ic[0]+';box-sizing:border-box;padding:2px;flex:none;',[
    h('span','display:block;width:100%;height:100%;border-radius:50%;background:conic-gradient('+ic[0]+' '+ic[1]+', transparent 0);')])}));}
  if(fe['当前环节'])out.push(bad('当前环节',f['当前环节'],fe['当前环节']));
  else out.push(cell({label:'当前环节',text:f['当前环节'],icon:h('span','width:18px;height:18px;border-radius:50%;background:var(--card);box-shadow:0 0 0 .5px var(--ring20);color:var(--fg2);font-size:10px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;',[RI[f['当前环节']]])}));
  if(fe['档位'])out.push(bad('档位',f['档位'],fe['档位']));
  else{var z=SZN[f['档位']],on='var(--fg2)',off='var(--off)';out.push(cell({label:'档位',text:f['档位']+'档',icon:h('span','flex:none;display:flex;align-items:flex-end;gap:1.5px;height:10px;',[
    h('span','width:3px;height:4px;border-radius:1px;background:'+on+';'),h('span','width:3px;height:7px;border-radius:1px;background:'+(z>=2?on:off)+';'),h('span','width:3px;height:10px;border-radius:1px;background:'+(z>=3?on:off)+';')])}));}
  if(fe['返工次数'])out.push(bad('返工次数',f['返工次数'],fe['返工次数']));
  else{var rw=parseInt(f['返工次数'],10),hot=rw>=2&&!d.done;  // 已完成的卡不报警（同 Q12）
    out.push(cell({label:'返工次数',text:rw+' 次',fg:rw===0?'var(--fg4)':hot?'var(--red-t)':'var(--fg)',fw:hot?'600':'500',sub:hot?'达到卡住条件':'',subFg:'var(--red-t)'}));}
  var ask=f['等你决定'];
  if(fe['等你决定'])out.push(bad('等你决定',ask,fe['等你决定']));
  else if(ask==='无')out.push(cell({label:'等你决定',text:'无',fg:'var(--fg4)'}));
  else if(d.done)out.push(cell({label:'等你决定',text:'有',title:ask}));
  else out.push(cell({label:'等你决定',text:'有，见上方',fg:'var(--org-t)',fw:'600'}));
  if(fe['更新时间'])out.push(bad('更新时间',f['更新时间'],fe['更新时间']));
  else out.push(cell({label:'更新时间',text:f['更新时间'],sub:d.ago,subFg:d.stale?'var(--red-t)':'#8e8e93'}));
  return h('div','display:grid;gap:1px;background:var(--sep);border-radius:10px;overflow:hidden;box-shadow:0 0 0 .5px var(--ring08);',out,{cls:'dp-fg'});
}
// 行内：`代码`、**加粗**、[文字](http(s) 链接)；图片 ![..](..) 按原文显示
function segs(text){
  var out=[],re=/(`[^`]+`)|(\*\*[^*]+\*\*)|(!?\[[^\]]+\]\([^)\s]+\))/g,last=0,m;
  while((m=re.exec(text))){
    if(m.index>last)out.push(document.createTextNode(text.slice(last,m.index)));
    if(m[1])out.push(h('span','font-family:'+MONO+';font-size:12px;background:var(--sep);padding:1px 4px;border-radius:4px;color:var(--fg2);',[m[1].slice(1,-1)]));
    else if(m[2])out.push(h('span','font-weight:600;',[m[2].slice(2,-2)]));
    else if(m[3].charAt(0)==='!')out.push(document.createTextNode(m[3]));
    else{var mm=/^\[([^\]]+)\]\(([^)]+)\)$/.exec(m[3]);
      if(/^https?:\/\//i.test(mm[2]))out.push(h('a','color:var(--blue);text-decoration:none;overflow-wrap:anywhere;',[mm[1]],{cls:'dp-a',href:mm[2],target:'_blank',rel:'noopener noreferrer'}));
      else out.push(document.createTextNode(mm[1]));}
    last=re.lastIndex;
  }
  if(last<text.length)out.push(document.createTextNode(text.slice(last)));
  return out;
}
/*MD-BEGIN*/
// 顶层条目开头的时间：(YYYY-)MM-DD( HH:MM)，后接全角或半角冒号（前后可有空格）。月日、时分不合法的不算时间
function itemTime(t){
  var m=/^((?:(\d{4})-)?(\d{2})-(\d{2})(?:[ \t]+(\d{2}):(\d{2}))?)[ \t]*[：:][ \t]*([\s\S]*)$/.exec(t);if(!m)return null;
  // 按月份定最多几日；2 月不带年份一律放行 29 日，带年份按该年是否闰年
  var y=m[2],mo=+m[3],d=+m[4];if(mo<1||mo>12||d<1)return null;
  var leap=y===undefined||(+y%4===0&&+y%100!==0)||+y%400===0;
  if(d>[31,leap?29:28,31,30,31,30,31,31,30,31,30,31][mo-1])return null;
  if(m[5]!==undefined&&(+m[5]>23||+m[6]>59))return null;
  return {raw:m[1],show:m[3]+'-'+m[4]+(m[5]!==undefined?' '+m[5]+':'+m[6]:''),rest:m[7]};
}
function parseMd(src){
  var blocks=[],code=null;
  (src||'').split(/\r?\n/).forEach(function(line){
    if(/^```/.test(line)){if(code){blocks.push({code:code.join('\n')});code=null;}else code=[];return;}
    if(code){code.push(line);return;}
    if(!line.trim())return;
    var hd=/^#{1,6}\s+(.*)$/.exec(line);if(hd){blocks.push({h:hd[1]});return;}
    var li=/^(\s*)([-*]|\d+\.)\s+(.*)$/.exec(line);
    if(li){var mark=/\d/.test(li[2])?li[2]:'•',lastB=blocks[blocks.length-1];
      if(li[1].length>=2&&lastB&&lastB.item){lastB.kids.push({mark:mark,t:li[3]});return;}
      var tm=itemTime(li[3]);
      blocks.push({item:true,mark:mark,ordered:/\d/.test(li[2]),time:tm?tm.show:'',full:tm?tm.raw:'',t:tm?tm.rest:li[3],kids:[]});return;}
    blocks.push({p:line});
  });
  if(code)blocks.push({code:code.join('\n')});
  return blocks;
}
/*MD-END*/
function logView(body){
  var blocks=parseMd(body),items=blocks.filter(function(b){return b.item;}).length;
  // 卡里至少一条带时间：保留 84px 时间列，没时间的条目时间格留空（有序条目的序号放进正文开头）；
  // 一条都没有：不要时间列，圆点和序号放在同宽的一列里右对齐，列宽按这张卡最长的序号定（至少两位数加点），正文起点一致
  var timed=blocks.some(function(b){return b.item&&b.time;});
  var markW=blocks.reduce(function(w,b){return b.item?Math.max(w,b.mark.length):w;},3)+'ch';
  var list=h('div','display:flex;flex-direction:column;gap:12px;max-width:620px;',blocks.map(function(b){
    if(b.item)return h('div','display:grid;grid-template-columns:'+(timed?'84px':'auto')+' minmax(0,1fr);column-gap:'+(timed?'12px':'8px')+';align-items:baseline;',[
      timed?h('span','font-size:12px;color:#8e8e93;font-variant-numeric:tabular-nums;white-space:nowrap;',[b.time],b.full?{title:b.full}:null)
        :h('span','display:block;width:'+markW+';text-align:right;font-size:13px;line-height:1.6;color:var(--fg4);font-variant-numeric:tabular-nums;white-space:nowrap;',[b.mark]),
      h('div','font-size:13px;line-height:1.6;color:var(--fg);min-width:0;overflow-wrap:anywhere;',(timed&&b.ordered?[b.mark+' ']:[]).concat(segs(b.t)).concat(b.kids.length?[
        h('div','display:flex;flex-direction:column;gap:2px;margin-top:4px;',b.kids.map(function(k){
          return h('div','display:grid;grid-template-columns:14px minmax(0,1fr);font-size:13px;line-height:1.55;color:var(--fg2);',[
            h('span','color:var(--fg4);',[k.mark]),h('span','min-width:0;overflow-wrap:anywhere;',segs(k.t))]);}))]:[]))]);
    if(b.h!==undefined)return h('div','font-size:13px;font-weight:600;color:var(--fg);margin-top:4px;',[b.h]);
    if(b.code!==undefined)return h('pre','margin:0;padding:8px 10px;background:var(--bg);border-radius:6px;font:12px/1.55 '+MONO+';white-space:pre-wrap;overflow-wrap:anywhere;color:var(--fg2);',[b.code]);
    return h('div','font-size:13px;line-height:1.6;color:var(--fg2);overflow-wrap:anywhere;',[b.p]);
  }));
  return h('section','display:flex;flex-direction:column;gap:10px;',[
    h('div','display:flex;align-items:center;gap:8px;',[h('span','font-size:13px;font-weight:600;',['进展记录']),
      h('span','font-size:12px;color:#8e8e93;font-variant-numeric:tabular-nums;',[items?items+' 条':'']),h('span','flex:1;'),
      items>15?h('button','appearance:none;border:0;background:transparent;border-radius:6px;padding:4px 6px;font:inherit;font-size:12px;font-weight:500;color:var(--blue);cursor:pointer;',['跳到最新 ↓'],{cls:'dp-tb',type:'button',on:function(){var b=st.body;if(b)b.scrollTo({top:b.scrollHeight,behavior:reduce?'auto':'smooth'});}}):null]),
    blocks.length?null:h('div','font-size:13px;color:var(--fg4);padding:6px 0;',['状态卡里还没有进展记录。']),list]);
}
function filesView(files){
  return h('section','display:flex;flex-direction:column;gap:8px;',[
    h('div','display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;',[h('span','font-size:13px;font-weight:600;',['同目录文件']),
      h('span','font-size:12px;color:#8e8e93;',[files.length?files.length+' 个':'']),h('span','font-size:11px;color:var(--fg4);',['这一版只列出，不能打开'])]),
    files.length?h('div','border-radius:10px;box-shadow:0 0 0 .5px var(--ring08);overflow:hidden;',files.map(function(f,i){
      return h('div','display:flex;align-items:center;gap:8px;padding:7px 12px;border-top:'+(i?'1px solid var(--sep)':'0')+';font-size:13px;color:var(--fg2);cursor:default;',[
        h('span','width:10px;height:12px;border-radius:2px;box-shadow:inset 0 0 0 1.2px var(--fg4);flex:none;'),
        h('span','overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;',[f.name],{title:f.name}),h('span','flex:1;'),
        h('span','font-size:12px;color:#8e8e93;font-variant-numeric:tabular-nums;white-space:nowrap;',[f.mt])]);}))
    :h('div','font-size:13px;color:var(--fg4);',['这个任务文件夹里只有 状态.md。'])]);
}
function locView(rel,full){
  var path=h('span','font:12px/1.5 '+MONO+';color:var(--fg2);overflow-wrap:anywhere;flex:1 1 220px;min-width:0;',[rel],{title:full});
  var btn=h('button',TB+'white-space:nowrap;',['复制完整路径'],{cls:'dp-tb',type:'button'});
  function show(label,fg){btn.textContent=label;btn.style.color=fg;clearTimeout(tCopy);tCopy=setTimeout(function(){btn.textContent='复制完整路径';btn.style.color='var(--blue)';},1500);}
  function fallback(){try{var r=document.createRange();r.selectNodeContents(path);path.textContent=full;r.selectNodeContents(path);var s=getSelection();s.removeAllRanges();s.addRange(r);}catch(e){}show('按 ⌘C 复制','var(--fg3)');}
  btn.addEventListener('click',function(){try{navigator.clipboard.writeText(full).then(function(){show('已复制 ✓','var(--fg3)');},fallback);}catch(e){fallback();}});
  return h('section','display:flex;flex-direction:column;gap:8px;',[h('span','font-size:13px;font-weight:600;',['文件位置']),
    h('div','display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:var(--bg);border-radius:8px;padding:6px 6px 6px 10px;',[path,btn])]);
}
function render(d){
  var kids=[],alerts=[];
  if(d.kind==='ok'){
    var ask=d.fields['等你决定'];
    if(ask&&ask!=='无'&&!d.done&&!d.fieldErr['等你决定'])alerts.push(mix(WAIT,{text:ask}));
    if(d.stuck)alerts.push(mix(RED,{title:'卡住',inline:d.stuck}));
  }
  if(d.errors.length){var rf=d.kind==='readfail';alerts.push(mix(RED,{title:rf?'读取失败':'格式有误',inline:rf?'':d.errors.length+' 处',
    lines:d.errors.map(function(t){return rf?t.replace(/^读取失败：/,''):t;})}));}
  if(alerts.length)kids.push(h('div','display:flex;flex-direction:column;gap:8px;',alerts.map(alertBox)));
  if(d.kind==='ok'){kids.push(cells(d));kids.push(logView(d.body));}
  if(d.kind==='raw'&&d.raw.trim())kids.push(h('section','display:flex;flex-direction:column;gap:8px;',[
    h('div','display:flex;align-items:baseline;gap:8px;',[h('span','font-size:13px;font-weight:600;',['文件原文']),h('span','font-size:12px;color:#8e8e93;',['解析不出字段，按原样显示'])]),
    h('pre','margin:0;padding:10px 12px;background:var(--bg);border-radius:8px;font:12px/1.6 '+MONO+';color:var(--fg2);white-space:pre-wrap;overflow-wrap:anywhere;',[d.raw])]));
  if(d.kind!=='readfail')kids.push(filesView(d.files));
  kids.push(locView(d.rel,d.full));
  return kids;
}
function known(path){var k=CARDS[path];return k?{p:k[0],n:k[1],rel:k[2]}:{p:'',n:path.split(/[\\/]/).slice(-2,-1)[0]||'',rel:'状态.md'};}
function load(path,opts){
  opts=opts||{};var my=++seq,k=known(path);clearTimeout(t150);if(ctl)try{ctl.abort();}catch(e){}
  ctl=window.AbortController?new AbortController():null;var timer=setTimeout(function(){if(ctl)ctl.abort();},10000);
  frame(k.p,k.n,'',[]);
  t150=setTimeout(function(){if(my===seq&&st)frame(k.p,k.n,'',[skeleton()]);},150);
  fetch('/detail?path='+encodeURIComponent(path),{cache:'no-store',signal:ctl?ctl.signal:undefined}).then(function(r){
    if(r.status===404)return {gone:true};if(!r.ok)throw new Error('http '+r.status);return r.json();
  }).then(function(d){
    if(my!==seq||!st)return;clearTimeout(t150);clearTimeout(timer);
    if(d.gone){frame(k.p,k.n,'',[stateView('gone'),locView(k.rel,path)]);return;}
    frame(d.p,d.n,opts.updated?d.now:'',render(d));
    if(opts.scroll)st.body.scrollTop=opts.scroll;
  }).catch(function(){if(my!==seq||!st)return;clearTimeout(t150);clearTimeout(timer);frame(k.p,k.n,'',[stateView('offline')]);});
}
function urlCard(){try{return new URLSearchParams(location.search).get('card');}catch(e){return null;}}
function dropUrlCard(){
  try{var q=new URLSearchParams(location.search);if(!q.has('card'))return;q.delete('card');q=q.toString();
    history.replaceState(history.state,'',location.pathname+(q?'?'+q:''));}catch(e){}
}
function open(path,opener,opts){
  opts=opts||{};if(urlCard()!==path)dropUrlCard();st={path:path,opener:opener,body:null,closeBtn:null};save();
  if(board){board.inert=true;board.setAttribute('aria-hidden','true');}
  root.classList.remove('on');root.classList.toggle('now',!!opts.restore);root.hidden=false;
  load(path,opts);
  if(opts.restore)root.classList.add('on');else{void dr.offsetWidth;requestAnimationFrame(function(){root.classList.add('on');});}
  if(st.closeBtn)st.closeBtn.focus();
}
function close(){
  if(!st)return;var o=st.opener,path=st.path;seq++;clearTimeout(t150);if(ctl)try{ctl.abort();}catch(e){}
  st=null;root.hidden=true;root.classList.remove('on');dr.textContent='';
  try{sessionStorage.removeItem(DK);}catch(e){}
  dropUrlCard();
  if(board){board.inert=false;board.removeAttribute('aria-hidden');}
  if(!o||!document.contains(o)||o.offsetParent===null){o=null;
    var as=document.querySelectorAll('a[href]');for(var i=0;i<as.length;i++){if(as[i].offsetParent!==null&&cardPath(as[i])===path){o=as[i];break;}}}
  if(!o){var ms=document.querySelectorAll('main');for(var j=0;j<ms.length;j++)if(ms[j].offsetParent!==null){o=ms[j];o.setAttribute('tabindex','-1');break;}}
  // 焦点回到卡片链接但不滚动（B48）：从 ?card= 打开时没有触发元素，focus() 默认会把页面滚到那张卡
  if(o){var y=window.scrollY;try{o.focus({preventScroll:true});}catch(e){o.focus();}if(window.scrollY!==y)window.scrollTo(window.scrollX,y);}
}
function cardPath(a){var href=a.getAttribute('href')||'';if(href.indexOf('/?card=')!==0)return null;try{return new URLSearchParams(href.slice(1)).get('card');}catch(e){return null;}}
document.addEventListener('click',function(e){
  if(e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
  var a=e.target.closest&&e.target.closest('a[href]');if(!a||root.contains(a))return;
  var path=cardPath(a);if(!path)return;e.preventDefault();open(path,a);
});
document.addEventListener('keydown',function(e){
  if(!st)return;
  if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();return;}
  if(e.key!=='Tab')return;
  var f=[].slice.call(dr.querySelectorAll('button,a[href],[tabindex]:not([tabindex="-1"])')).filter(function(x){return !x.disabled&&x.offsetParent!==null;});
  if(!f.length){e.preventDefault();return;}
  var first=f[0],last=f[f.length-1],cur=document.activeElement;
  if(!dr.contains(cur)){e.preventDefault();(e.shiftKey?last:first).focus();}
  else if(e.shiftKey&&cur===first){e.preventDefault();last.focus();}
  else if(!e.shiftKey&&cur===last){e.preventDefault();first.focus();}
},true);
window.addEventListener('pagehide',save);
var saved=null;try{saved=JSON.parse(sessionStorage.getItem(DK)||'null');}catch(e){}
var want=urlCard();
if(want&&!(saved&&saved.path===want))open(want,null,{restore:true});
else if(saved&&typeof saved.path==='string')open(saved.path,null,{restore:true,updated:auto,scroll:saved.scroll|0});
})();"""


class ConfigError(Exception):
    pass


def load_config(path: Path) -> dict:
    """每次请求都重读；读不了时抛 ConfigError（不像 build.load_config 那样直接退出进程）。"""
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"找不到配置文件：{path}")
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ConfigError(f"配置文件读不了：{path}（{e}）")
    if not isinstance(config, dict) or not isinstance(config.get("projects", []), list):
        raise ConfigError(f"配置文件格式不对：{path}")
    return config


def project_roots(config: dict, config_path: Path) -> list[Path]:
    roots = []
    for project in config.get("projects", []):
        if isinstance(project, dict) and isinstance(project.get("path"), str):
            roots.append(build.resolve(project["path"], config_path.parent))
    return roots


def fingerprint(config_path: Path) -> str:
    """指纹 = 配置文件内容 + 各状态卡的路径、修改时间、大小（+ 哪些项目目录不存在）。"""
    h = hashlib.sha256()
    try:
        raw = config_path.read_bytes()
    except OSError as e:
        h.update(f"config-unreadable:{e}".encode())
        return h.hexdigest()[:16]
    h.update(raw)
    try:
        config = load_config(config_path)
    except ConfigError:
        return h.hexdigest()[:16]
    for root in project_roots(config, config_path):
        h.update(f"\0root:{root}".encode())
        if not root.exists():
            h.update(b"\0missing")
            continue
        for p in build.find_cards(root):
            try:
                st = p.stat()
                h.update(f"\0{p}\0{st.st_mtime_ns}\0{st.st_size}".encode())
            except OSError:
                h.update(f"\0{p}\0gone".encode())
    return h.hexdigest()[:16]


def card_link(path: Path) -> str:
    """服务模式下卡片和“格式有误”行的链接：看板页带 card 参数，加载后自动打开这张卡的面板。"""
    return "/?card=" + quote(str(path), safe="")


def card_title(card: build.Card) -> tuple[str, str]:
    """面板标题区的（项目, 任务）。字段解析不出来时：项目用配置里的项目名，任务用任务文件夹名。"""
    return (card.fields.get("项目") or card.source, card.fields.get("任务") or card.path.parent.name)


def _json_for_script(value: object) -> str:
    text = json.dumps(value, ensure_ascii=True)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_page(config_path: Path, now: datetime | None = None) -> str:
    now = now or datetime.now()
    fp = fingerprint(config_path)  # 先算指纹再读卡：读卡期间有变化，下一次轮询会发现
    config = load_config(config_path)
    cards, missing = build.scan(config, config_path)
    good = [c for c in cards if not c.errors]
    bad = [c for c in cards if c.errors]
    initials = build.project_initials(build.project_list(config, good, {m.name for m in missing}))
    roots = {p.get("name", p.get("path", "")): build.resolve(p["path"], config_path.parent)
             for p in config.get("projects", []) if isinstance(p, dict) and isinstance(p.get("path"), str)}
    # 面板打开瞬间（数据还没回来、卡已被删、连不上服务）标题区用的信息：路径 → [项目, 任务, 相对路径]
    known = {}
    for c in cards:
        root = roots.get(c.source)
        rel = os.path.relpath(c.path, root) if root else c.path.name
        known[str(c.path)] = [*card_title(c), rel]
    panel = (PANEL_SCRIPT.replace("__CARDS__", _json_for_script(known))
             .replace("__PI__", _json_for_script(initials)).replace("__SK__", SCROLL_KEY)
             .replace("__RI__", _json_for_script(build.ROLE_INITIAL)))  # 岗位头像首字，唯一来源在 build.py（B34）
    script = LIVE_SCRIPT.replace("__FP__", fp).replace("__SK__", SCROLL_KEY).replace("__MS__", str(POLL_MS))
    return build.render(good, bad, config, now, missing, link=card_link,
                        stamp=f"更新于 {now.strftime('%H:%M')} · 只读 · 自动刷新",
                        extra_script=panel + "\n" + script, extra_css=PANEL_CSS)


def split_body(text: str) -> str:
    """状态卡正文：字段区（两行 --- 之间）后面的部分。没有字段区时返回空串。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return "\n".join(lines[i + 1:]).strip("\n")
    return ""


def sibling_files(card_path: Path) -> list[dict]:
    """同目录的其他文件：只给文件名和修改时间，不读内容。跳过隐藏文件、子目录和符号链接。"""
    out = []
    try:
        entries = list(os.scandir(card_path.parent))
    except OSError:
        return out
    for entry in entries:
        name = _nfc(entry.name)
        if name == build.CARD_NAME or name.startswith("."):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            mtime = entry.stat(follow_symlinks=False).st_mtime
        except OSError:
            continue
        out.append((mtime, name))
    out.sort()
    return [{"name": name, "mt": datetime.fromtimestamp(mtime).strftime("%m-%d %H:%M")} for mtime, name in out]


def card_detail(real: Path, config_path: Path, now: datetime | None = None) -> dict:
    """详情面板的数据。real 必须是 allowed_card 放行过的路径。
    格式错误、卡住原因都用看板同一套函数（build.read_card_safe / build.stuck_reasons）算。"""
    now = now or datetime.now()
    config = load_config(config_path)
    stale_days = int(config.get("stale_days", 3))
    real_n = _nfc(str(real))
    source, root_real = "", None
    for project in config.get("projects", []):
        if not (isinstance(project, dict) and isinstance(project.get("path"), str)):
            continue
        root = build.resolve(project["path"], config_path.parent)
        rr = os.path.realpath(root)
        if root.exists() and _inside(real_n, _nfc(rr)):
            source, root_real = project.get("name", project["path"]), rr
            break
    card = build.read_card_safe(real, source)
    p, n = card_title(card)
    data = {
        "p": p, "n": n, "full": str(real),
        "rel": os.path.relpath(real, root_real) if root_real else real.name,
        "errors": list(card.errors), "fields": {}, "fieldErr": {}, "stuck": "", "done": False,
        "ago": "", "stale": False, "body": "", "raw": "", "files": [], "now": now.strftime("%H:%M"),
    }
    if card.errors and card.errors[0].startswith("读取失败："):
        data["kind"] = "readfail"
        return data
    try:
        text = real.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:  # 两次读取之间文件变了
        data.update(kind="readfail", errors=[f"读取失败：{getattr(e, 'strerror', None) or type(e).__name__}"])
        return data
    data["files"] = sibling_files(real)
    if not card.fields and card.errors:  # 文件为空，或开头缺少字段区
        data.update(kind="raw", raw=text)
        return data
    data.update(kind="ok", fields={k: card.fields.get(k, "") for k in build.REQUIRED},
                fieldErr=dict(card.field_errors), body=split_body(text), done=card.done)
    if card.updated:
        mins = int((now - card.updated).total_seconds() // 60)
        data["ago"] = build.ago_text(mins)
        data["stale"] = not card.done and (now - card.updated).days > stale_days
    if not card.errors:  # 字段有误时不判断卡住（看板也不把这类卡算作任务）
        data["stuck"] = " · ".join(build.stuck_reasons(card, now, stale_days))
    return data


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _inside(path: str, root: str, mod=os.path) -> bool:
    """path 在 root 里（或就是 root）。不同盘符、一个绝对一个相对时 commonpath 抛 ValueError，算不在。
    Windows 下 ntpath.commonpath 比较时不分大小写，但返回值保留 path 的大小写，所以这里的 == 是区分大小写的：
    大小写不一致一律不算在里面（偏严）。两边都先经过 realpath，真实存在的路径大小写会被规范成一样。"""
    try:
        return mod.commonpath([path, root]) == root
    except ValueError:
        return False


IS_WINDOWS = os.name == "nt"
_DRIVE_ABS = re.compile(r"[A-Za-z]:[\\/]")


def windows_raw_ok(raw: str, roots: list[str]) -> bool:
    r"""Windows 下碰文件系统之前的纯字符串检查（默认拒绝），只放行两种写法：
    1. 盘符开头的绝对路径 C:\…；
    2. UNC 路径 \\服务器\共享\…，且字面上就在某个配置的项目目录里（项目本身放在网络共享上时）。
    其余一律拒绝：\\?\、\\.\ 设备路径，\??\ 这类 NT 路径，只有根没有盘符的 \foo，
    以及不在项目目录里的 UNC。原因：对 UNC 路径做 realpath / isfile 会去连那台主机，
    恶意网页让浏览器请求 /detail?path=\\恶意主机\x 就可能把 Windows 登录凭据的哈希发出去。"""
    if _DRIVE_ABS.match(raw):
        return True
    if raw[:2] not in ("\\\\", "//", "\\/", "/\\"):
        return False
    norm = ntpath.normcase(ntpath.normpath(raw))
    if norm.startswith(("\\\\?\\", "\\\\.\\")):
        return False
    for root in roots:
        r = ntpath.normcase(ntpath.normpath(root))
        if r.startswith("\\\\") and not r.startswith(("\\\\?\\", "\\\\.\\")) and _inside(norm, r, ntpath):
            return True
    return False


def allowed_card(raw: str, config_path: Path) -> Path | None:
    """返回允许读取的状态卡真实路径；不允许就返回 None。默认拒绝。"""
    if not raw or "\0" in raw or not os.path.isabs(raw):
        return None
    try:
        config = load_config(config_path)
    except ConfigError:
        return None
    roots = project_roots(config, config_path)
    if IS_WINDOWS and not windows_raw_ok(raw, [str(r) for r in roots]):
        return None  # 先做纯字符串检查，过了才碰文件系统
    try:
        real = os.path.realpath(raw)  # 解析 .. 和符号链接
    except (OSError, ValueError):
        return None
    if _nfc(os.path.basename(real)) != build.CARD_NAME or not os.path.isfile(real):
        return None
    real_n = _nfc(real)
    for root in roots:
        if not root.exists():
            continue
        root_real = _nfc(os.path.realpath(root))
        if not _inside(real_n, root_real):
            continue
        # 还得是看板扫描得到的卡（跳过 node_modules 等目录、不跟随目录符号链接，与看板一致）
        for p in build.find_cards(root):
            if _nfc(os.path.realpath(p)) == real_n:
                return Path(real)
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "SoloCoBoard"
    sys_version = ""
    config_path: Path = build.CONFIG_PATH
    now: datetime | None = None

    def log_message(self, format: str, *args) -> None:  # 安静一点：只记错误
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _send(self, code: int, body: bytes, ctype: str, head_only: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _text(self, code: int, text: str, head_only: bool = False) -> None:
        self._send(code, text.encode("utf-8"), "text/plain; charset=utf-8", head_only)

    def do_HEAD(self) -> None:
        self._route(head_only=True)

    def do_GET(self) -> None:
        self._route(head_only=False)

    def _route(self, head_only: bool) -> None:
        if not self._host_ok():
            self._text(403, "只允许通过 127.0.0.1 或 localhost 访问", head_only)
            return
        url = urlsplit(self.path)
        try:
            if url.path == "/":
                page = render_page(self.config_path, self.now)
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8", head_only)
            elif url.path == "/fingerprint":
                self._text(200, fingerprint(self.config_path), head_only)
            elif url.path == "/detail":
                values = parse_qs(url.query, keep_blank_values=True).get("path", [])
                real = allowed_card(values[0], self.config_path) if len(values) == 1 else None
                if real is None:
                    self._text(404, "找不到", head_only)
                    return
                body = json.dumps(card_detail(real, self.config_path, self.now), ensure_ascii=False)
                self._send(200, body.encode("utf-8"), "application/json; charset=utf-8", head_only)
            else:
                self._text(404, "找不到", head_only)
        except ConfigError as e:
            self._text(500, str(e), head_only)
        except Exception as e:  # 服务不能因为一次请求出错就停
            sys.stderr.write(f"[serve] 处理 {url.path} 出错：{type(e).__name__}: {e}\n")
            try:
                self._text(500, f"看板生成出错：{type(e).__name__}: {e}", head_only)
            except OSError:
                pass


def make_server(port: int, config_path: Path, now: datetime | None = None) -> ThreadingHTTPServer:
    handler = type("BoardHandler", (Handler,), {"config_path": config_path, "now": now})
    server = ThreadingHTTPServer((HOST, port), handler)
    server.daemon_threads = True
    return server


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SoloCo 进度看板本地小服务（只监听 127.0.0.1）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口，默认 {DEFAULT_PORT}")
    parser.add_argument("--open", action="store_true", help="启动后用浏览器打开")
    parser.add_argument("--config", help="指定配置文件（同 build.py）")
    parser.add_argument("--now", help=argparse.SUPPRESS)  # 测试用：固定“现在”，格式 YYYY-MM-DD HH:MM
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    build.utf8_stdio()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    config_path = Path(args.config).expanduser().resolve() if args.config else build.default_config_path()
    now = None
    if args.now:
        try:
            now = datetime.strptime(args.now, build.TIME_FORMAT)
        except ValueError:
            sys.exit(f"--now 格式应为 YYYY-MM-DD HH:MM，现在是「{args.now}」")
    try:
        load_config(config_path)
    except ConfigError as e:
        sys.exit(str(e))
    try:
        server = make_server(args.port, config_path, now)
    except OSError as e:
        sys.exit(f"端口 {args.port} 用不了：{e}（换一个：--port 9000）")
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"SoloCo 看板已启动：{url}")
    print(f"配置文件：{config_path}")
    print("只监听本机；页面开着时每 30 秒检查一次状态卡变化。按 Ctrl+C 退出。")
    sys.stdout.flush()
    if args.open:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print("\n看板服务已停止。")


if __name__ == "__main__":
    main()
