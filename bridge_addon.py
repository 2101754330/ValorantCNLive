# -*- coding: utf-8 -*-
"""mitmproxy addon for ValorantCNLive.

- 向 WeGame 助手页(www.wegame.com.cn/helper/valorant/*)的 HTML 里注入 /__agent.js
- /__agent_cmd  -> 返回命令 JSON (来自 <data>/cmd.json)，同时刷新 agent_seen 时间戳
- /__agent_sink -> 接收页面里执行结果，追加到 <data>/sink.jsonl
- 对 wegame 域名去掉 if-none-match/if-modified-since，保证刷新时能拿到完整 HTML 再注入
- 顺手抓取游戏客户端自己的选人/对局匹配响应（/pregame/v1/matches/<id>、
  /core-game/v1/matches/<id>），把「玩家 Subject -> 本局英雄 CharacterID」写到
  <data>/match_live.json。这些请求是游戏客户端本来就发的，只读保存，不重放、不修改。
数据目录由环境变量 VACNL_DATA_DIR 指定。
"""
import gzip
import json
import os
import re
import time

from mitmproxy import http

DATA_DIR = os.environ.get("VACNL_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
CMD_FILE = os.path.join(DATA_DIR, "cmd.json")
SINK_FILE = os.path.join(DATA_DIR, "sink.jsonl")
SEEN_FILE = os.path.join(DATA_DIR, "agent_seen.txt")
ERR_FILE = os.path.join(DATA_DIR, "addon_err.log")
LIVE_FILE = os.path.join(DATA_DIR, "match_live.json")
os.makedirs(DATA_DIR, exist_ok=True)

FORCE_FULL_HOSTS = ("wegame.gtimg.com", "game.gtimg.cn", "wegame.com.cn", "val.qq.com")
MATCH_PATH_RE = re.compile(r"^/(pregame|core-game)/v1/matches/([0-9a-fA-F-]{36})/?$")
_live_memo = {"match_id": "", "sig": "", "ts": 0.0}

AGENT_JS = r"""
(function(){
  if (window.__vacnlAgent) return; window.__vacnlAgent = true;
  var done = {}; var fails = 0;
  var CONC = 8, REQ_TIMEOUT = 4000;
  function sleep(ms){ return new Promise(function(r){ setTimeout(r, ms); }); }
  async function postSink(out){
    for(var k=0;k<2;k++){
      try{
        await fetch('/__agent_sink', {method:'POST', headers:{'content-type':'application/json'},
          body: JSON.stringify(out), credentials:'include', cache:'no-store'});
        return;
      }catch(e){ await sleep(200); }
    }
  }
  async function fetchOne(it, i){
    var lastErr = '';
    for(var attempt=0; attempt<2; attempt++){
      var ac = (typeof AbortController !== 'undefined') ? new AbortController() : null;
      var tm = ac ? setTimeout(function(){ try{ ac.abort(); }catch(e){} }, REQ_TIMEOUT) : null;
      try{
        var opt = {method:'POST',
          headers:{'content-type':'application/json','trpc-caller':'wegame.pallas.web.Valorant'},
          body: JSON.stringify(it.body || {}), credentials:'include', cache:'no-store'};
        if(ac) opt.signal = ac.signal;
        var resp = await fetch(it.url, opt);
        var text = await resp.text();
        if(tm) clearTimeout(tm);
        return {i:i, status:resp.status, text:text};
      }catch(e){
        if(tm) clearTimeout(tm);
        lastErr = String(e);
        if(attempt === 0) await sleep(350);
      }
    }
    return {i:i, ok:false, error:lastErr || 'fetch failed'};
  }
  async function runBatch(items){
    var out = new Array(items.length); var next = 0;
    async function worker(){
      while(true){
        var i = next++;
        if(i >= items.length) return;
        out[i] = await fetchOne(items[i], i);
      }
    }
    var ws = [];
    var n = Math.min(CONC, items.length);
    for(var w=0; w<n; w++) ws.push(worker());
    await Promise.all(ws);
    return out;
  }
  async function loop(){
    try{
      var r = await fetch('/__agent_cmd?ts=' + Date.now(), {cache:'no-store', credentials:'include'});
      if(!r.ok) throw new Error('cmd http ' + r.status);
      var cmd = await r.json();
      fails = 0;
      if(cmd && cmd.id && !done[cmd.id]){
        done[cmd.id] = 1;
        var out = {id: cmd.id, ok: true, page: location.href};
        try{
          if(cmd.type === 'batch'){
            out.results = await runBatch(cmd.items || []);
          } else if(cmd.type === 'fetch'){
            var rr = await fetchOne({url: cmd.url, body: cmd.body || {}}, 0);
            out.status = rr.status || 0;
            out.text = rr.text || '';
            if(rr.ok === false){ out.ok = false; out.error = rr.error || 'fetch failed'; }
          }
        }catch(e){ out.ok = false; out.error = String((e && e.stack) || e); }
        await postSink(out);
      }
    }catch(e){
      fails++;
      // 不永久停止：浏览器标签页休眠/网络抖动/代理重启后恢复轮询即可自动接上
      await sleep(Math.min(4000, 400 * Math.min(fails, 8)));
    }
    setTimeout(loop, 250);
  }
  loop();
})();
"""


def _log_err(msg):
    try:
        with open(ERR_FILE, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def _extract_live_players(obj):
    """从选人/对局匹配 JSON 里递归提取 subject -> character_id / team 信息。

    兼容两种结构：
      * pregame: AllyTeam.Players[] 里是队友（可能还有空的 EnemyTeam.Players）
      * core-game: 顶层 Players[] 含双方 10 人，每一项带 TeamID
    字段名大小写不敏感；只保留核心字段，不保存 token 等无关内容。
    """
    out = {}

    def _valid_subject(v):
        return isinstance(v, str) and len(v) == 36 and v.count("-") == 4

    def walk(node, team=None, ally=None, in_players=False):
        if isinstance(node, dict):
            t = team
            for k in ("TeamID", "teamId", "team_id"):
                v = node.get(k)
                if isinstance(v, str) and v.strip():
                    t = v.strip()
                    break
            subj = ""
            for k in ("Subject", "subject", "playerSubject", "player_subject"):
                v = node.get(k)
                if _valid_subject(v):
                    subj = v.lower()
                    break
            char = None
            for k in ("CharacterID", "characterId", "characterID", "character_id",
                      "AgentID", "agentId", "agent_id"):
                if k in node:
                    v = node.get(k)
                    char = v.strip().lower() if isinstance(v, str) else ""
                    break
            if subj and (char is not None or in_players):
                e = out.setdefault(subj, {"subject": subj, "character_id": "", "team": "", "ally": None})
                if char:
                    e["character_id"] = char
                if t:
                    e["team"] = t
                if ally is not None:
                    e["ally"] = ally
            for k, v in node.items():
                kl = str(k).lower()
                a2 = ally
                if kl == "allyteam":
                    a2 = True
                elif kl == "enemyteam":
                    a2 = False
                walk(v, t, a2, in_players or kl == "players")
        elif isinstance(node, list):
            for it in node:
                walk(it, team, ally, in_players)

    try:
        walk(obj)
    except Exception:
        return {}
    return out


def _save_live_match(kind, match_id, obj):
    """把同一场比赛的多次响应合并后写入 match_live.json（先写临时文件再原子替换）。"""
    global _live_memo
    try:
        players = _extract_live_players(obj)
        if not players:
            return
        mid = (match_id or "").lower()
        now = time.time()
        merged = {}
        try:
            with open(LIVE_FILE, "r", encoding="utf-8") as f:
                prev = json.load(f)
            if isinstance(prev, dict) and str(prev.get("match_id") or "").lower() == mid:
                for s, e in (prev.get("players") or {}).items():
                    if isinstance(e, dict):
                        merged[str(s).lower()] = dict(e)
        except Exception:
            merged = {}
        for s, e in players.items():
            old = merged.get(s) or {}
            merged[s] = {
                "subject": s,
                "character_id": e.get("character_id") or old.get("character_id") or "",
                "team": e.get("team") or old.get("team") or "",
                "ally": e.get("ally") if e.get("ally") is not None else old.get("ally"),
            }
        data = {
            "ts": now,
            "kind": kind,
            "match_id": mid,
            "state": str(obj.get("State") or obj.get("state") or ""),
            "players": merged,
        }
        sig = json.dumps(merged, sort_keys=True, ensure_ascii=False)
        if (_live_memo.get("match_id") == mid and _live_memo.get("sig") == sig
                and now - float(_live_memo.get("ts") or 0) < 4.0):
            return
        tmp = LIVE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, LIVE_FILE)
        _live_memo = {"match_id": mid, "sig": sig, "ts": now}
    except Exception as e:
        _log_err("LIVE " + repr(e))


def _capture_live_match(kind, match_id, resp):
    txt = ""
    try:
        txt = resp.get_text(strip=False) or ""
    except Exception:
        txt = ""
    if not txt:
        try:
            raw = resp.content or b""
            if raw[:2] == b"\x1f\x8b":
                txt = gzip.decompress(raw).decode("utf-8", "replace")
            else:
                txt = raw.decode("utf-8", "replace")
        except Exception:
            return
    txt = txt.strip()
    if not txt or txt[0] not in "{[":
        return
    try:
        obj = json.loads(txt)
    except Exception:
        return
    if isinstance(obj, dict):
        _save_live_match(kind, match_id, obj)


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
        # 1) 保存游戏客户端自己的选人/对局匹配响应（只读，不改响应）
        if host.endswith(".val.qq.com") or host == "val.qq.com":
            mm = MATCH_PATH_RE.match(flow.request.path.split("?")[0])
            if mm and flow.response is not None and getattr(flow.response, "status_code", 0) == 200:
                _capture_live_match(mm.group(1), mm.group(2), flow.response)
        # 2) 给 WeGame 助手页注入桥接脚本
        ct = (flow.response.headers.get("content-type") or "").lower() if flow.response is not None else ""
        if "text/html" in ct and "wegame.com.cn" in host:
            raw = flow.response.content or b""
            if b"__agent.js" not in raw:
                html = raw.decode("utf-8", "replace")
                inject = '<script src="/__agent.js?v=3"></script>'
                if "</body>" in html:
                    html = html.replace("</body>", inject + "</body>", 1)
                else:
                    html += inject
                flow.response.content = html.encode("utf-8")
    except Exception as e:
        _log_err("RESP " + repr(e))
