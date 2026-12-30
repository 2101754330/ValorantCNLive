# -*- coding: utf-8 -*-
"""mitmproxy addon for ValorantCNLive.

- 向 WeGame 无畏契约助手页(www.wegame.com.cn/helper/valorant/*)的 HTML 里注入 /__agent.js
- /__agent_cmd  -> 异步长轮询返回命令 JSON (来自 <data>/cmd.json)，有任务毫秒级唤醒返回，同时刷新 agent_seen 时间戳并防重复派发
- /__agent_sink -> 接收页面里执行结果，追加到 <data>/sink.jsonl，并标记已完成、清空 cmd.json
- 仅对 WeGame 无畏契约助手 HTML GET 去掉 if-none-match/if-modified-since，不修改游戏客户端请求头
- 只读抓取游戏客户端自己的选人/对局匹配响应（/pregame/v1/matches/<id>[/(select|lock)/<agent>]、
  /core-game/v1/matches/<id>），把「玩家 Subject -> 本局英雄 CharacterID/TeamID」写到
  <data>/match_live.json。这些请求是游戏客户端本来就发的，只读保存，不重放、不修改。
数据目录由环境变量 VACNL_DATA_DIR 指定。
"""
import asyncio
import gzip
import json
import os
import re
import time
from collections import deque
from urllib.parse import parse_qs, urlsplit

from mitmproxy import http

DATA_DIR = os.environ.get("VACNL_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
CMD_FILE = os.path.join(DATA_DIR, "cmd.json")
SINK_FILE = os.path.join(DATA_DIR, "sink.jsonl")
SEEN_FILE = os.path.join(DATA_DIR, "agent_seen.txt")
ERR_FILE = os.path.join(DATA_DIR, "addon_err.log")
LIVE_FILE = os.path.join(DATA_DIR, "match_live.json")
os.makedirs(DATA_DIR, exist_ok=True)

MATCH_PATH_RE = re.compile(
    r"^/(pregame|core-game)/v1/matches/([0-9a-fA-F-]{36})(?:/(?:select|lock)/[0-9a-fA-F-]{36})?/?$"
)
BODY_CLOSE_RE = re.compile(r"</body>", re.IGNORECASE)

_live_memo = {"match_id": "", "sig": "", "ts": 0.0}
_seen_mids = deque(maxlen=32)  # 记录近期出现过的 match_id 顺序，防上一局延迟响应覆盖新一局
_dispatched = {}              # cmd_id -> dispatch timestamp (anti-duplicate lease)
_finished_q = deque(maxlen=256)
_finished_set = set()
_reload_epoch = 0             # /__agent.js 重载计数：唤醒并结束旧页面的挂起长轮询
_cid_seq = {}                 # client_id -> latest poll sequence（同页面新请求顶掉旧挂起）
_active_waiters = 0
_LONG_POLL_SEC = 12.0
_LONG_POLL_STEP = 0.08
_MAX_WAITERS = 4

AGENT_JS = r"""
(function(){
  if (window.__vacnlAgent) return; window.__vacnlAgent = true;
  var done = {}, doneOrder = []; var fails = 0;
  var CONC = 8, REQ_TIMEOUT = 7000, CMD_TIMEOUT = 18000;
  var cid = Math.random().toString(36).slice(2, 10);
  function markDone(id){
    if(done[id]) return;
    done[id] = 1;
    doneOrder.push(id);
    if(doneOrder.length > 100){
      var old = doneOrder.shift();
      delete done[old];
    }
  }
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
    var delay = 50;
    var tStart = Date.now();
    var ranCmd = false;
    try{
      var ac = (typeof AbortController !== 'undefined') ? new AbortController() : null;
      var tm = ac ? setTimeout(function(){ try{ ac.abort(); }catch(e){} }, CMD_TIMEOUT) : null;
      var r;
      try{
        var opt = {cache:'no-store', credentials:'include'};
        if(ac) opt.signal = ac.signal;
        r = await fetch('/__agent_cmd?wait=1&cid=' + cid + '&ts=' + Date.now(), opt);
      }finally{
        if(tm) clearTimeout(tm);
      }
      if(!r.ok) throw new Error('cmd http ' + r.status);
      var cmd = await r.json();
      fails = 0;
      if(cmd && cmd.id && !done[cmd.id]){
        ranCmd = true;
        markDone(cmd.id);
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
        delay = 30;
      }else if(Date.now() - tStart < 300){
        // 刚被重载顶掉或并发挂起满额时稍作停顿，避免空转
        delay = 350;
      }
    }catch(e){
      fails++;
      // 不永久停止：浏览器标签页休眠/网络抖动/代理重启后恢复长轮询即可自动接上
      delay = Math.min(4000, 400 * Math.min(fails, 8));
    }
    setTimeout(loop, delay);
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


def _is_wegame_host(host):
    h = (host or "").lower()
    return h == "wegame.com.cn" or h.endswith(".wegame.com.cn")


def _is_valorant_helper_path(path):
    pl = (path or "").lower()
    if "/api/" in pl or pl.startswith("/helper/setting/"):
        return False
    return "valorant" in pl


def _mark_finished(cmd_id):
    if not cmd_id:
        return
    _dispatched.pop(cmd_id, None)
    if cmd_id in _finished_set:
        return
    if len(_finished_q) == _finished_q.maxlen:
        evicted = _finished_q[0]
        _finished_set.discard(evicted)
    _finished_q.append(cmd_id)
    _finished_set.add(cmd_id)
    try:
        if os.path.exists(CMD_FILE):
            with open(CMD_FILE, "rb") as f:
                cur = json.loads((f.read() or b"null").decode("utf-8", "ignore"))
            if isinstance(cur, dict) and cur.get("id") == cmd_id:
                tmp = CMD_FILE + ".done.tmp"
                with open(tmp, "wb") as f:
                    f.write(b"null")
                os.replace(tmp, CMD_FILE)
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
        # 若已切到更新的对局 match_id，忽略上一局延迟到达的旧响应
        if mid and _seen_mids and mid in _seen_mids and _seen_mids[-1] != mid:
            return
        if mid and (not _seen_mids or _seen_mids[-1] != mid):
            _seen_mids.append(mid)
        merged = {}
        prev_kind = ""
        try:
            with open(LIVE_FILE, "r", encoding="utf-8") as f:
                prev = json.load(f)
            if isinstance(prev, dict) and str(prev.get("match_id") or "").lower() == mid:
                prev_kind = str(prev.get("kind") or "")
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
        # 一旦进入 core-game，不被延后的 pregame 轮询降级回 pregame
        final_kind = "core-game" if (kind == "core-game" or prev_kind == "core-game") else kind
        data = {
            "ts": now,
            "kind": final_kind,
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


def _touch_seen(now=None):
    try:
        with open(SEEN_FILE, "w") as f:
            f.write(str(now if now is not None else time.time()))
    except Exception:
        pass


def _cmd_file_sig():
    try:
        st = os.stat(CMD_FILE)
        return (st.st_mtime_ns, st.st_size)
    except Exception:
        return None


def _try_take_cmd(now=None):
    """检查 cmd.json 中是否有未完成且未在租约内的命令；命中则登记派发租约并返回原始字节。"""
    t = now if now is not None else time.time()
    try:
        if not os.path.exists(CMD_FILE):
            return None
        with open(CMD_FILE, "rb") as f:
            raw = f.read() or b"null"
        parsed = json.loads(raw.decode("utf-8", "ignore"))
        if not (isinstance(parsed, dict) and parsed.get("id")):
            return None
        cid = str(parsed["id"])
        if len(_dispatched) > 64:
            for k in list(_dispatched.keys()):
                if t - _dispatched[k] > 120.0:
                    _dispatched.pop(k, None)
        if cid in _finished_set:
            return None
        if cid in _dispatched and t - _dispatched[cid] < 15.0:
            return None
        _dispatched[cid] = t
        return raw
    except Exception:
        return None


async def request(flow: "http.HTTPFlow"):
    global _reload_epoch, _active_waiters
    try:
        host = (flow.request.pretty_host or "").lower()
        parts = urlsplit(flow.request.path)
        path = parts.path
        if _is_wegame_host(host):
            if path == "/__agent.js":
                # 页面重载意味着旧页面已取消未完成请求，立即释放派发租约并唤醒旧挂起长轮询
                _dispatched.clear()
                _reload_epoch += 1
                flow.response = http.Response.make(200, AGENT_JS.encode("utf-8"),
                                                   {"content-type": "application/javascript; charset=utf-8",
                                                    "cache-control": "no-store"})
                return
            if path == "/__agent_cmd":
                now = time.time()
                _touch_seen(now)
                last_sig = _cmd_file_sig()
                data = _try_take_cmd(now)
                qs = parse_qs(parts.query)
                want_wait = (qs.get("wait") or [""])[0] == "1"
                if data is None and want_wait and _active_waiters < _MAX_WAITERS:
                    client_id = (qs.get("cid") or ["default"])[0][:24]
                    if len(_cid_seq) > 32:
                        _cid_seq.clear()
                    my_seq = _cid_seq.get(client_id, 0) + 1
                    _cid_seq[client_id] = my_seq
                    my_epoch = _reload_epoch
                    deadline = now + _LONG_POLL_SEC
                    last_seen = now
                    last_recheck = now
                    _active_waiters += 1
                    try:
                        while True:
                            await asyncio.sleep(_LONG_POLL_STEP)
                            cur_t = time.time()
                            if cur_t >= deadline:
                                break
                            if my_epoch != _reload_epoch or _cid_seq.get(client_id) != my_seq:
                                break
                            if getattr(getattr(flow, "client_conn", None), "timestamp_end", None) is not None:
                                break
                            if cur_t - last_seen >= 4.0:
                                _touch_seen(cur_t)
                                last_seen = cur_t
                            sig = _cmd_file_sig()
                            # 文件变动立刻尝试取任务；若存在超时租约每秒顺带复查一次
                            if sig != last_sig or (sig is not None and cur_t - last_recheck >= 1.0):
                                last_sig = sig
                                last_recheck = cur_t
                                got = _try_take_cmd(cur_t)
                                if got is not None:
                                    data = got
                                    break
                    finally:
                        _active_waiters = max(0, _active_waiters - 1)
                flow.response = http.Response.make(200, data if data is not None else b"null",
                                                   {"content-type": "application/json; charset=utf-8",
                                                    "cache-control": "no-store"})
                return
            if path == "/__agent_sink":
                body = flow.request.content or b""
                try:
                    with open(SINK_FILE, "ab") as f:
                        f.write(body.replace(b"\n", b" ") + b"\n")
                except Exception:
                    pass
                try:
                    obj = json.loads(body.decode("utf-8", "ignore"))
                    if isinstance(obj, dict) and obj.get("id"):
                        _mark_finished(str(obj["id"]))
                except Exception:
                    pass
                flow.response = http.Response.make(200, b'{"ok":true}', {"content-type": "application/json"})
                return
            # 仅对 WeGame 无畏契约助手页 HTML GET 去缓存，保证刷新能拿到完整 HTML 注入；绝不改动游戏或 API 请求头
            if flow.request.method == "GET" and _is_valorant_helper_path(path):
                for k in ("if-none-match", "if-modified-since"):
                    if k in flow.request.headers:
                        del flow.request.headers[k]
                flow.request.headers["cache-control"] = "no-cache"
    except Exception as e:
        _log_err("REQ " + repr(e))


def response(flow: "http.HTTPFlow"):
    try:
        host = (flow.request.pretty_host or "").lower()
        path = flow.request.path.split("?")[0]
        # 1) 保存游戏客户端自己的选人/对局匹配响应（只读，不改响应）
        if host.endswith(".val.qq.com") or host == "val.qq.com":
            mm = MATCH_PATH_RE.match(path)
            if mm and flow.response is not None and getattr(flow.response, "status_code", 0) == 200:
                _capture_live_match(mm.group(1), mm.group(2), flow.response)
            return
        # 2) 仅给 WeGame 无畏契约助手页注入桥接脚本（避免向商店页/设置页/其他游戏页注入）
        if flow.response is None or not _is_wegame_host(host) or not _is_valorant_helper_path(path):
            return
        ct = (flow.response.headers.get("content-type") or "").lower()
        if "text/html" in ct:
            raw = flow.response.content or b""
            if b"__agent.js" not in raw:
                html = raw.decode("utf-8", "replace")
                inject = '<script src="/__agent.js?v=7"></script>'
                if BODY_CLOSE_RE.search(html):
                    html = BODY_CLOSE_RE.sub(lambda m: inject + m.group(0), html, count=1)
                else:
                    html += inject
                flow.response.content = html.encode("utf-8")
    except Exception as e:
        _log_err("RESP " + repr(e))
