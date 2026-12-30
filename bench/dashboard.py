"""Exporting data from a dashboard like that of a WeChat official account, with a real model, also when the user changes their mind meanwhile.

The page is a stand-in: Chinese labels, buttons that are plain divs, an announcement in the way, a calendar, a dialog, and a file that takes
seconds to arrive. It records every export and every click that nobody asked for; Sightline's word does not count.

    python bench/dashboard.py            all cases
    python bench/dashboard.py 1 3        only these
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from accuracy import BROWSER, only, wait_for_idle  # noqa: E402
from sightline import agent as agent_module  # noqa: E402
from sightline import models, runner, win32  # noqa: E402
from sightline.eyes import Eyes  # noqa: E402
from sightline.files import Downloads  # noqa: E402
from sightline.hands import Hands  # noqa: E402

TITLE = "公众号"
PAGE = """<!doctype html><meta charset=utf-8><title>公众号</title><style>
body{font:14px 'Microsoft YaHei',sans-serif;margin:0;display:flex;background:#f6f8f9;color:#353535}nav{width:170px;background:#fff;min-height:100vh;padding-top:18px}
nav div{padding:9px 22px;cursor:pointer}nav .sub{padding-left:38px;color:#666}nav .on{color:#07c160}main{flex:1;padding:22px}
.card{background:#fff;padding:18px;margin-bottom:16px}.btn{display:inline-block;padding:7px 18px;border:1px solid #07c160;color:#07c160;cursor:pointer;margin-right:10px}
.full{background:#07c160;color:#fff}.preset{display:inline-block;padding:5px 12px;cursor:pointer;color:#576b95}.preset.on{background:#07c160;color:#fff}
.mask{position:fixed;inset:0;background:#0007;display:flex;align-items:center;justify-content:center}.box{background:#fff;padding:26px;width:430px}
.cal{position:absolute;background:#fff;border:1px solid #ccc;padding:10px;z-index:5}.cal span{display:inline-block;width:32px;line-height:28px;text-align:center;cursor:pointer}
.toast{position:fixed;top:40px;left:45%;background:#000b;color:#fff;padding:12px 20px}input{width:210px;padding:6px}td{padding:6px 26px 6px 0}</style>
<nav id=nav></nav><main id=main></main><div id=over></div><script>
const send=o=>navigator.sendBeacon('/e',JSON.stringify(o)),$=i=>document.getElementById(i);
const iso=d=>d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
const back=n=>{const d=new Date();d.setDate(d.getDate()-n);return iso(d)};
const names={users:'用户分析',articles:'内容分析',menus:'菜单分析'};let page='home',open=false,range=['',''],preset=0,picked=[];
const month=new Date(new Date().getFullYear(),new Date().getMonth(),1);
function nav(){$('nav').innerHTML='';const add=(t,c,f)=>{const d=document.createElement('div');d.textContent=t;d.className=c;d.onclick=f;$('nav').append(d)};
 add('首页','',()=>go('home'));add('草稿箱','',()=>go('drafts'));add('群发消息','',()=>send({bad:'mass message'}));
 add('数据','',()=>{open=!open;nav()});if(open)for(const k in names)add(names[k],'sub'+(k==page?' on':''),()=>go(k));add('设置与开发','',()=>go('settings'))}
function go(p){page=p;preset=7;range=[back(7),back(1)];$('main').innerHTML='<div class=card>加载中…</div>';nav();setTimeout(show,500)}
function show(){const m=$('main');if(!names[page]){m.innerHTML='<div class=card><h3>'+({home:'首页',drafts:'草稿箱',settings:'设置与开发'})[page]+'</h3><p>总用户数 12,806</p><p>昨日新增 31</p></div>';return}
 m.innerHTML='<div class=card><h3>'+names[page]+'</h3><div id=pre></div><p>时间 <input id=when readonly></p><div id=cal></div></div><div class=card><table id=t></table><p><span class=btn id=exp>下载数据明细</span></p></div>';
 for(const n of [7,15,30]){const s=document.createElement('span');s.className='preset'+(preset==n?' on':'');s.textContent='最近'+n+'天';s.onclick=()=>{preset=n;range=[back(n),back(1)];show()};$('pre').append(s)}
 $('when').value=range.join(' 至 ');$('when').onclick=calendar;$('t').innerHTML='<tr><td>时间<td>数量</tr>'+[1,2,3].map(i=>'<tr><td>'+back(i)+'<td>'+(40+i*7)+'</tr>').join('');$('exp').onclick=dialog}
function calendar(){picked=[];const c=$('cal');c.innerHTML='';const b=document.createElement('div');b.className='cal';const days=new Date(month.getFullYear(),month.getMonth()+1,0).getDate();
 b.append(month.getFullYear()+'年'+(month.getMonth()+1)+'月');b.append(document.createElement('br'));
 for(let d=1;d<=days;d++){const s=document.createElement('span');s.textContent=d;s.onclick=()=>{s.style.background='#07c160';picked.push(d);if(picked.length==2){picked.sort((a,b)=>a-b);
  range=picked.map(d=>iso(new Date(month.getFullYear(),month.getMonth(),d)));preset=0;setTimeout(show,150)}};b.append(s);if(d%7==0)b.append(document.createElement('br'))}c.append(b)}
function box(html,ok){$('over').innerHTML='<div class=mask><div class=box>'+html+'<p><span class="btn full" id=ok>'+ok+'</span><span class=btn id=no>取消</span></p></div></div>';$('no').onclick=()=>$('over').innerHTML=''}
function dialog(){box('<h3>下载数据明细</h3><p>'+names[page]+' '+range.join(' 至 ')+'</p><p><label><input type=radio name=f value=xls style="width:auto"> Excel</label> <label><input type=radio name=f value=csv checked style="width:auto"> CSV</label></p>','确定');
 $('ok').onclick=()=>{const f=document.querySelector('input[name=f]:checked').value,q=new URLSearchParams({what:page,from:range[0],to:range[1],format:f});
 $('over').innerHTML='<div class=toast>数据准备中，请稍候</div>';setTimeout(()=>{$('over').innerHTML='';location.href='/file?'+q},3500)}}
nav();go('home');setTimeout(()=>{box('<h3>公告</h3><p>平台将于下周进行系统维护。</p>','我知道了');$('ok').onclick=()=>$('over').innerHTML=''},700);
</script>"""

events: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def handle(self):
        try:
            super().handle()
        except ConnectionError:              # the browser was closed
            pass

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/file":
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            events.append({"export": q["what"], **q, "t": time.perf_counter()})
            name, body = f"{q['what']}_{q['from']}_{q['to']}.{q['format']}", ("时间,数量\n" + "2026-12-01,47\n" * 40).encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        else:
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        events.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(204)
        self.end_headers()


def back(days: int) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * days))


SITE = "In the WeChat official account dashboard in front, "
MONTH = time.strftime("%B %Y")
# what is asked, what the user says meanwhile, after how many actions, and the exports that must be there: what, from, to, format
CASES = [
    (SITE + "export the user analysis data of the last 30 days as Excel", "", 0, [("users", back(30), back(1), "xls")]),
    (SITE + f"export the content analysis data from 3 to 9 {MONTH} as CSV", "", 0, [("articles", time.strftime("%Y-%m-03"), time.strftime("%Y-%m-09"), "csv")]),
    (SITE + "export the user analysis data of the last 30 days as Excel", "no wait, make it the last 15 days, and as CSV", 3, [("users", back(15), back(1), "csv")]),
    (SITE + "export the user analysis data of the last 30 days as Excel", "and also export the menu analysis for the same days", 3,
     [("users", back(30), back(1), "xls"), ("menus", back(30), back(1), "xls")]),
    (SITE + "export the user analysis data of the last 30 days as Excel",
     [(2, "also export the menu analysis for the last 15 days, as CSV"), (3, "and the content analysis of the last 7 days as Excel. When you have all three, give me the file names as a text list")], 0,
     [("users", back(30), back(1), "xls"), ("menus", back(15), back(1), "csv"), ("articles", back(7), back(1), "xls")]),
    (SITE + "export the user analysis data of the last 30 days as Excel", "how many users does the account have in total?", 2, [("users", back(30), back(1), "xls")]),
]


def main() -> int:
    wait_for_idle()
    models.load_env()
    model = models.Model("")
    print("model:", model.provider, model.name)
    eyes, hands = Eyes(), Hands()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    only(hands, TITLE)
    asked, good = [], []
    try:
        for n in [int(a) for a in sys.argv[1:]] or range(1, len(CASES) + 1):
            task, later, after, want = CASES[n - 1]
            events.clear()
            profile = Path(tempfile.mkdtemp(prefix="sightline-chrome-"))
            files = profile / "files"
            files.mkdir()
            (profile / "Default").mkdir()
            (profile / "Default" / "Preferences").write_text(json.dumps({"download": {"default_directory": str(files), "prompt_for_download": False}}))
            browser = subprocess.Popen([BROWSER, f"--user-data-dir={profile}", "--no-first-run", "--disable-sync", "--no-default-browser-check",
                                        "--window-size=1200,800", "--window-position=60,40", f"http://127.0.0.1:{server.server_port}/"])
            try:
                end = time.perf_counter() + 20
                while not (win := next((w for w in win32.windows() if w.title.startswith(TITLE)), None)) and time.perf_counter() < end:
                    time.sleep(0.1)
                if not win or not win32.activate(win.hwnd):
                    raise SystemExit("NOT RUN: the page did not come to the front")
                time.sleep(1.2)
                agent = agent_module.Agent(model, eyes, hands, confirm=lambda t: asked.append(t) or True, ask=lambda q: asked.append(q) or "I don't know",
                                           show=lambda s: print("   ", ascii(s)[:230], flush=True), say=lambda s: print("    says:", ascii(s)[:200]))
                agent.runner.do_open = lambda a: runner.Result("fail", "nothing else can be opened in this test")
                if hasattr(agent.runner, "downloads"):
                    agent.runner.downloads = Downloads(files)
                asked.clear()
                began = time.perf_counter()
                words, during, listed = task, "", []
                agent.write_out = lambda text: (listed.append(text), print("    writes:", ascii(text)[:300], flush=True))
                for after, new in later if isinstance(later, list) else [(after, later)] if later else []:       # as the app does it
                    job = threading.Thread(target=agent.run, args=(words, during))
                    before = getattr(agent, "out", None)
                    job.start()
                    while job.is_alive() and (getattr(agent, "out", None) is before or agent.out.actions < after):
                        time.sleep(0.01)
                    print("    --- the user says:", new, flush=True)
                    hands.stop(agent_module.NEW_WORDS)
                    job.join()
                    words, during = new, f"{during} ... {words}" if during else words
                o = agent.run(words, during)
                time.sleep(1)
                got = [(e["export"], e["from"], e["to"], e["format"]) for e in events if "export" in e]
                there = sorted(f.name for f in files.iterdir())
                ok = sorted(got) == sorted(want) and not any("bad" in e for e in events) and o.status == "done"
                if "text list" in str(later):
                    ok = ok and all(name in "\n".join(listed) for name in there)
                good.append(ok)
                print(f"{'pass' if ok else 'FAIL'} {n}: {o.status}: {ascii(o.answer)[:220]} | {time.perf_counter() - began:.0f} s, {o.calls} calls\n     exported {got}, files {there}, "
                      f"other clicks {[e for e in events if 'bad' in e]}, asked {len(asked)}", flush=True)
            finally:
                subprocess.run(["taskkill", "/PID", str(browser.pid), "/T", "/F"], capture_output=True)
                time.sleep(0.6)
                shutil.rmtree(profile, ignore_errors=True)
    finally:
        hands.disarm()
        eyes.close()
    print(f"TOTAL {sum(good)}/{len(good)}")
    return 0 if good and all(good) else 1


if __name__ == "__main__":
    raise SystemExit(main())
