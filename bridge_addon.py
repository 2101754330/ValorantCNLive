# -*- coding: utf-8 -*-
"""mitmproxy addon for ValorantCNLive.

- 向 WeGame 助手页(www.wegame.com.cn/helper/valorant/*)的 HTML 里注入 /__agent.js
- /__agent_cmd  -> 返回命令 JSON (来自 <data>/cmd.json)，同时刷新 agent_seen 时间戳
- /__agent_sink -> 接收页面里执行结果，追加到 <data>/sink.jsonl
- 对 wegame 域名去掉 if-none-match/if-modified-since，保证刷新时能拿到完整 HTML 再注入
数据目录由环境变量 VACNL_DATA_DIR 指定。
"""
import json
import os
import time

from mitmproxy import http

DATA_DIR = os.environ.get("VACNL_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
CMD_FILE = os.path.join(DATA_DIR, "cmd.json")
SINK_FILE = os.path.join(DATA_DIR, "sink.jsonl")
SEEN_FILE = os.path.join(DATA_DIR, "agent_seen.txt")
ERR_FILE = os.path.join(DATA_DIR, "addon_err.log")
os.makedirs(DATA_DIR, exist_ok=True)

FORCE_FULL_HOSTS = ("wegame.gtimg.com", "game.gtimg.cn", "wegame.com.cn", "val.qq.com")

AGENT_JS = r"""
(function(){
  if (window.__vacnlAgent) return; window.__vacnlAgent = true;
  var done = {}; var failCount = 0; var stopped = false;
  async function loop(){
    if (stopped) return;
    try{
      var r = await fetch('/__agent_cmd?ts=' + Date.now(), {cache:'no-store', credentials:'include'});
      if(!r.ok) throw new Error('cmd http ' + r.status);
      failCount = 0;
      var cmd = await r.json();
      if(!cmd || !cmd.id || done[cmd.id]) return;
      done[cmd.id] = 1;
      var out = {id: cmd.id, ok: true, page: location.href};
      try{
        if(cmd.type === 'batch'){
          out.results = [];
          for(var i=0;i<cmd.items.length;i++){
            var it = cmd.items[i];
            try{
              var resp = await fetch(it.url, {method:'POST', headers:{'content-type':'application/json','trpc-caller':'wegame.pallas.web.Valorant'}, body: JSON.stringify(it.body || {}), credentials:'include'});
              out.results.push({i:i, status:resp.status, text: await resp.text()});
            }catch(e){ out.results.push({i:i, ok:false, error:String(e)}); }
          }
        } else if(cmd.type === 'fetch'){
          var resp2 = await fetch(cmd.url, {method:'POST', headers:{'content-type':'application/json','trpc-caller':'wegame.pallas.web.Valorant'}, body: JSON.stringify(cmd.body || {}), credentials:'include'});
          out.status = resp2.status; out.text = await resp2.text();
        }
      }catch(e){ out.ok = false; out.error = String((e && e.stack) || e); }
      try{ await fetch('/__agent_sink', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify(out), credentials:'include'}); }catch(e){}
    }catch(e){
      failCount++;
      if(failCount >= 3){ stopped = true; }
    }
  }
  setInterval(loop, 700);
  loop();
})();
"""


def _log_err(msg):
    try:
        with open(ERR_FILE, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def request(flow: "http.HTTPFlow"):
    try:
        path = flow.request.path.split("?")[0]
        if path == "/__agent.js":
            flow.response = http.Response.make(200, AGENT_JS.encode("utf-8"),
                                               {"content-type": "application/javascript; charset=utf-8",
                                                "cache-control": "no-store"})
            return
        if path == "/__agent_cmd":
            try:
                with open(SEEN_FILE, "w") as f:
                    f.write(str(time.time()))
            except Exception:
                pass
            data = b"null"
            try:
                if os.path.exists(CMD_FILE):
                    with open(CMD_FILE, "rb") as f:
                        data = f.read() or b"null"
            except Exception:
                pass
            flow.response = http.Response.make(200, data, {"content-type": "application/json; charset=utf-8",
                                                            "cache-control": "no-store"})
            return
        if path == "/__agent_sink":
            try:
                body = flow.request.content or b""
                with open(SINK_FILE, "ab") as f:
                    f.write(body.replace(b"\n", b" ") + b"\n")
            except Exception:
                pass
            flow.response = http.Response.make(200, b'{"ok":true}', {"content-type": "application/json"})
            return
        host = flow.request.pretty_host
        if any(host.endswith(h) for h in FORCE_FULL_HOSTS):
            for k in ("if-none-match", "if-modified-since"):
                if k in flow.request.headers:
                    del flow.request.headers[k]
            flow.request.headers["cache-control"] = "no-cache"
    except Exception as e:
        _log_err("REQ " + repr(e))


def response(flow: "http.HTTPFlow"):
    try:
        host = flow.request.pretty_host
        ct = (flow.response.headers.get("content-type") or "").lower()
        if "text/html" in ct and "wegame.com.cn" in host:
            raw = flow.response.content or b""
            if b"__agent.js" not in raw:
                html = raw.decode("utf-8", "replace")
                inject = '<script src="/__agent.js?v=2"></script>'
                if "</body>" in html:
                    html = html.replace("</body>", inject + "</body>", 1)
                else:
                    html += inject
                flow.response.content = html.encode("utf-8")
    except Exception as e:
        _log_err("RESP " + repr(e))