#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ValorantCNLive —— 无畏契约国服「同局全员战绩」独立桌面程序.

链路:
  ShooterGame.log (国服)  --Subject-->  WeGame 助手页 in-page agent  --fetch-->  WeGame 战绩接口
  (日志给 10 个 subject)              (mitmproxy 注入 /__agent.js)          (GetRoleInfo/GetBattleReport/GetRadarInfo/GetRecentBattles)

用法:
  双击 run.bat                      -> 打开桌面窗口（本机 Edge 的 app 模式窗口）
  python ValorantCNLive.py --selftest   -> 无界面自检（开桥→等页面刷新→查询→打印→还原）
  python ValorantCNLive.py --demo      -> 界面载入上次查询结果（不连数据源，用于看界面）
"""
import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import winreg
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP_TITLE = "ValorantCNLive · 无畏契约国服 同局全员战绩"
FROZEN = bool(getattr(sys, "frozen", False))          # 打包成 exe 后为 True
APP_DIR = Path(__file__).resolve().parent
RES_DIR = Path(getattr(sys, "_MEIPASS", str(APP_DIR)))  # exe 内资源目录
DATA_DIR = Path(os.environ.get("VACNL_HOME") or
                ((os.environ.get("LOCALAPPDATA") or str(Path.home())) + os.sep + "ValorantCNLive"))
RUNTIME_DIR = DATA_DIR / "runtime"
CONF_DIR = DATA_DIR / "mitmconf"
RUNNER_DIR = DATA_DIR / "runner"          # 稳定缓存的自身 exe 副本（供 --mitmdump 子进程使用）
RUNNER_EXE = RUNNER_DIR / "ValorantCNLive.runner.exe"
RUNNER_SHA = RUNNER_DIR / "runner.sha256"
VENV_DIR = DATA_DIR / "venv"
MITMDUMP = VENV_DIR / "Scripts" / "mitmdump.exe"
ADDON_FILE = (RES_DIR / "bridge_addon.py") if FROZEN else (APP_DIR / "bridge_addon.py")
CONFIG_FILE = DATA_DIR / "config.json"
RESULT_FILE = DATA_DIR / "last_result.json"
LIVE_FILE = RUNTIME_DIR / "match_live.json"
PROXY_PORT = 8080
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

HKCU = winreg.HKEY_CURRENT_USER
INET_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
CERT_ROOT_KEY = r"Software\Microsoft\SystemCertificates\Root\Certificates"

SRC = "valorant_web"
URL_VAL = "/api/v1/wegame.pallas.game.ValBattle/"
URL_CAR = "/api/v1/wegame.web.val.ValCareerData/"
URL_PXY = "/api/v1/wegame.pallas.game.ValProxy/"

# 仅对 WeGame 与游戏客户端对局匹配域名启用 TLS 解密，其他本机应用（豆包/飞书/浏览器等）全部直连透传
MITM_ALLOW_HOSTS = (
    r"^(?:www\.)?wegame\.com\.cn(?::\d+)?$",
    r"^[a-z0-9-]+-glz-[a-z0-9-]+\.val\.qq\.com(?::\d+)?$",
)
MITM_LOG_MAX_BYTES = 1024 * 1024
PLAYER_CACHE_TTL = 480.0      # 本机玩家资料短期缓存（8 分钟）：连打/切阶段时跳过已查玩家，仅查新面孔

SUBJ_RE = re.compile(
    r"Subject had empty display name\.\s*([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
# 连续两局撞到同一批对手时，已缓存过显示名的对手不会再打 Subject 警告，
# 但进入 INGAME 时聊天/好友在线状态仍会按 Subject 打这两句日志；用来把漏掉的对手补回来。
PRESENCE_RE = re.compile(
    r"(?:No name found for incoming presence\s+|Notified to update friend `)"
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
# 进入选人阶段（PREGAME）的日志标记：之后的 Subject 都属于这一局（选人阶段就写全了）
PREGAME_RE = re.compile(r"Loopstate changed from \w+ to PREGAME")
LOG_TS_RE = re.compile(r"^\[(\d{4})\.(\d{2})\.(\d{2})-(\d{2})\.(\d{2})\.(\d{2})")
GAMENAME_RE = re.compile(r"GameName=([^,\r\n]*), TagLine=")
SPAWN_RE = re.compile(r"Connection restored player=(.+?) (?:alive|managedDropOut)=")
SPAWNED_RE = re.compile(r"spawned=([A-Za-z0-9]+)_PC_C")
GETPLAYER_RE = re.compile(r"Pregame_GetPlayer[^\n]*?/players/([0-9a-fA-F-]{36})")
PARTY_PLAYER_RE = re.compile(r"Party_FetchPlayer[^\n]*?/players/([0-9a-fA-F-]{36})")
PREGAME_MATCH_RE = re.compile(r"QueryName:\s*\[Pregame_GetMatch\][^\n]*?/pregame/v1/matches/([0-9a-fA-F-]{36})")
COREGAME_MATCH_RE = re.compile(r"QueryName:\s*\[CoreGame_FetchMatch\][^\n]*?/core-game/v1/matches/([0-9a-fA-F-]{36})")
MATCH_URL_FALLBACK_RE = re.compile(r"/(?:core-game|pregame)/v1/matches/([0-9a-fA-F-]{36})")
MAP_LOAD_RE = re.compile(r"LogMapLoadModel:\s*Update:\s*\[Map Name:\s*([A-Za-z0-9_]+)\s*\|")
CURCHAR_RE = re.compile(r"Current character:\s*(?:Default__)?([A-Za-z0-9]+)_PC_C")
LOCK_RE = re.compile(r"Pregame_(?:Lock|Select)Character[^\n]*?/(?:lock|select)/([0-9a-fA-F-]{36})")
# 日志里同一局内队友和对手的 Subject 是分两批写入的：队友在 PREGAME 后 0~10 秒内，
# 对手在约 40~80 秒后；间隔超过这个秒数就视为换了一批（对手）。
TEAM_BATCH_GAP_SECONDS = 20
# 组队好友不会写「Subject had empty display name」，只能从这句 MMR 查询日志里找回来；
# 只回看选人开始前这段时间内的查询，作为本局同队好友的候选。
MMR_FETCH_RE = re.compile(r"QueryName: \[MMR_FetchPlayer\][^\n]*?/mmr/v1/players/([0-9a-fA-F-]{36})")
PARTY_LOOKBACK_SECONDS = 7200
PLACEHOLDER_NAME_RE = re.compile(r"^玩家(\d+)$")

# WeGame 助手 JS 里的段位表 (Tier -> 段位名)
RANK_TABLE = [(27, "源能战魂"), (24, "神话"), (21, "超凡"), (18, "钻石"), (15, "铂金"),
              (12, "黄金"), (9, "白银"), (6, "青铜"), (3, "黑铁")]

# 英雄 UUID（WeGame 战绩里的 characterId）-> 国服中文名（valorant-api.com /v1/agents?language=zh-CN）
AGENT_NAMES = {
    "e370fa57-4757-3604-3648-499e1f642d3f": "盖可",
    "dade69b4-4f5a-8528-247b-219e5a1facd6": "黑梦",
    "5f8d3a7f-467b-97f3-062c-13acf203c006": "铁臂",
    "cc8b64c8-4b25-4ff9-6e7f-37b4da43d235": "钢锁",
    "b444168c-4e35-8076-db47-ef9bf368f384": "钛狐",
    "f94c3b30-42be-e959-889c-5aa313dba261": "雷兹",
    "22697a3d-45bf-8dd7-4fec-84a9e28c69d7": "尚勃勒",
    "601dbbe7-43ce-be57-2a40-4abd24953621": "K/O",
    "6f2a04ca-43e0-be17-7f36-b3908627744d": "斯凯",
    "117ed9e3-49f3-6512-3ccf-0cada7e3823b": "零",
    "320b2a48-4d9b-a075-30f1-1f93a9b638fa": "猎枭",
    "7c8a4701-4de6-9355-b254-e09bc2a34b72": "迷核",
    "1e58de9c-4950-5125-93e9-a0aee9f98746": "奇乐",
    "95b78ed7-4637-86d9-7e41-71ba8c293152": "海神",
    "efba5359-4016-a1e5-7626-b1ae76895940": "维斯",
    "707eab51-4836-f488-046a-cda6bf494859": "蝰蛇",
    "ddd5a15c-4fbe-42fa-3789-11a55ca5ee04": "遐思",
    "eb93336a-449b-9c1b-0a54-a891f7921d69": "不死鸟",
    "92eeef5d-43b5-1d4a-8d03-b3927a09034b": "禁灭",
    "41fb69c1-4189-7b37-f117-bcaf1e96f1bf": "星礈",
    "9f0d8ba9-4140-b941-57d3-a7ad57c6b417": "炼狱",
    "0e38b510-41a8-5780-5e8f-568b2a4f2d6c": "壹决",
    "1dbf2edd-4729-0984-3115-daa5eed44993": "暮蝶",
    "bb2a4828-46eb-8cd1-e765-15848195d751": "霓虹",
    "7f94d92c-4234-0a36-9646-3a87eb8b5c89": "夜露",
    "df1cb487-4902-002e-5c17-d28e83e78588": "幻棱",
    "569fdd95-4d10-43ab-ca70-79becc718b46": "贤者",
    "a3bfb853-43b2-7238-a4f1-ad90e9e46bcc": "芮娜",
    "8e253930-4c05-31dd-1b6c-968525494517": "幽影",
    "add6443a-41bd-e414-f6ad-e58d267f4e95": "捷风",
}
# 日志里的英雄内部代号（xxx_PC_C）-> 中文名（查找时忽略大小写，兼容 AggroBot 等写法）
CODENAME_CN = {
    "AggroBot": "盖可", "BountyHunter": "黑梦", "Breach": "铁臂", "Cable": "钢锁", "Cashew": "钛狐",
    "Clay": "雷兹", "Deadeye": "尚勃勒", "Grenadier": "K/O", "Guide": "斯凯", "Gumshoe": "零",
    "Hunter": "猎枭", "Iris": "迷核", "Miks": "迷核", "Killjoy": "奇乐", "Mage": "海神",
    "Nox": "维斯", "Pandemic": "蝰蛇", "Paprika": "遐思", "Hush": "遐思", "Phoenix": "不死鸟",
    "Pine": "禁灭", "Rift": "星礈", "Sarge": "炼狱", "Sequoia": "壹决", "Smonk": "暮蝶",
    "Sprinter": "霓虹", "Stealth": "夜露", "Terra": "幻棱", "Thorne": "贤者", "Vampire": "芮娜",
    "Wraith": "幽影", "Wushu": "捷风",
}
CODENAME_CN_LOW = {k.lower(): v for k, v in CODENAME_CN.items()}
AGENT_CN_SET = set(AGENT_NAMES.values()) | set(CODENAME_CN.values())

# 地图内部代号 -> 国服中文名（valorant-api.com /v1/maps?language=zh-CN）
MAP_NAMES = {
    "Ascent": "亚海悬城",
    "Bonsai": "霓虹町",
    "Canyon": "裂变峡谷",
    "Duality": "源工重镇",
    "Foxtrot": "微风岛屿",
    "Infinity": "幽邃地窟",
    "Jam": "莲华古城",
    "Juliett": "日落之城",
    "Pitt": "深海明珠",
    "Plummet": "天枢云阙",
    "Port": "森寒冬港",
    "Rook": "盐海矿镇",
    "Triad": "隐世修所",
    "HURM_Alley": "商街",
    "HURM_Bowl": "古城",
    "HURM_Helix": "渔市",
    "HURM_HighTide": "乱次元",
    "HURM_Yard": "小镇",
    "AbilityDraft": "异变轮战",
    "Skirmish_A": "斗牛 1",
    "Skirmish_B": "斗牛 2",
    "Skirmish_C": "斗牛 3",
    "Skirmish_D": "斗牛 4",
    "Skirmish_E": "斗牛 5",
    "NPEV2": "基础训练",
    "Range": "靶场",
    "RangeV2": "靶场",
}
MAP_NAMES_LOW = {k.lower(): v for k, v in MAP_NAMES.items()}
NON_MATCH_MAPS = {"init", "mainmenuv2", "characterselectpersistentlevel"}


def map_label(code):
    raw = str(code or "").strip().split("/")[-1]
    if not raw:
        return ""
    return MAP_NAMES_LOW.get(raw.lower(), raw)


def _norm_id(s):
    return re.sub(r"[^0-9a-f]", "", str(s or "").lower())


def rank_label(t):
    try:
        t = int(t or 0)
    except Exception:
        t = 0
    if t < 3:
        return "未定级"
    for base, name in RANK_TABLE:
        if t >= base:
            if base == 27:
                return name
            return "%s%d" % (name, t - base + 1)
    return "未定级"


# --------------------------------------------------------------------------- config
def cfg_load():
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def cfg_save(c):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, CONFIG_FILE)


DEFAULT_LOGS = [
    Path(r"E:\Tencent Games\VALORANT\live\ShooterGame\Saved\Logs\ShooterGame.log"),
    Path(r"D:\Tencent Games\VALORANT\live\ShooterGame\Saved\Logs\ShooterGame.log"),
    Path(r"C:\Tencent Games\VALORANT\live\ShooterGame\Saved\Logs\ShooterGame.log"),
]


def detect_log_path():
    p = cfg_load().get("log_path")
    if p and Path(p).exists():
        return Path(p)
    for p in DEFAULT_LOGS:
        if p.exists():
            return p
    import string
    tail = "live/ShooterGame/Saved/Logs/ShooterGame.log"
    rels = ("Tencent Games/VALORANT", "WeGameApps/VALORANT", "VALORANT", "Games/VALORANT",
            "Program Files/VALORANT", "Program Files (x86)/VALORANT")
    for d in string.ascii_uppercase[2:]:          # C..Z
        root = Path(d + ":/")
        try:
            if not root.exists():
                continue
        except Exception:
            continue
        for rel in rels:
            try:
                cand = root / rel / tail
                if cand.exists():
                    return cand
            except Exception:
                pass
        for pat in ("*/VALORANT/" + tail, "*/*/VALORANT/" + tail, "*/*/*/VALORANT/" + tail):
            try:
                hits = list(root.glob(pat))
            except Exception:
                hits = []
            if hits:
                return hits[0]
    return DEFAULT_LOGS[0]


def _log_line_dt(line):
    """日志行开头的 UTC 时间戳（不带 +8 小时）。"""
    m = LOG_TS_RE.match(line)
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                        int(m.group(4)), int(m.group(5)), int(m.group(6)))
    except Exception:
        return None


def _last_pregame_boundary(txt):
    """最近一次进入选人阶段（PREGAME）的边界。返回 (match, 行首, 行尾, 该行原始时间)。"""
    m = None
    for mm in PREGAME_RE.finditer(txt):
        m = mm
    if m is None:
        return None, 0, 0, None
    ls = txt.rfind("\n", 0, m.start()) + 1
    le = txt.find("\n", m.end())
    if le < 0:
        le = len(txt)
    return m, ls, le, _log_line_dt(txt[ls:le])


def _read_log_text(log_path, tail_bytes=0):
    """读取游戏日志。

    当 tail_bytes==0 且文件较大（>4MB）时，从文件尾按块倒查最近一次 `to PREGAME`，
    并往前多保留 4MB（用于回查选人前的 MMR_FetchPlayer 组队好友与 self_subject），
    同时在需要时补读文件开头的 256KB；既避免每次扫描整份 10MB+ 日志，
    也杜绝固定 2MB 截断导致长对局丢掉 PREGAME / 组队好友的问题。
    """
    try:
        p = Path(log_path)
        sz = p.stat().st_size
        if tail_bytes and sz > tail_bytes:
            with open(p, "rb") as f:
                f.seek(-int(tail_bytes), os.SEEK_END)
                raw = f.read()
            return raw.decode("utf-8", "ignore")
        if sz <= 4_500_000:
            return p.read_text(encoding="utf-8", errors="ignore")
        marker = b"to PREGAME"
        lookback = 4_000_000
        chunk = 2_000_000
        with open(p, "rb") as f:
            end = sz
            found = -1
            while end > 0:
                start = max(0, end - chunk)
                read_end = min(sz, end + len(marker))
                f.seek(start)
                buf = f.read(read_end - start)
                pos = buf.rfind(marker)
                if pos >= 0:
                    found = start + pos
                    break
                end = start
            if found >= 0:
                win_start = max(0, found - lookback)
                if win_start == 0:
                    f.seek(0)
                    return f.read().decode("utf-8", "ignore")
                f.seek(win_start)
                tail_raw = f.read()
                head_raw = b""
                if b"Pregame_GetPlayer" not in tail_raw and b"Party_FetchPlayer" not in tail_raw:
                    f.seek(0)
                    head_raw = f.read(min(262_144, win_start))
                return (head_raw + b"\n" + tail_raw).decode("utf-8", "ignore")
            f.seek(0)
            return f.read().decode("utf-8", "ignore")
    except Exception:
        return ""


def recent_subjects(log_path, n=10):
    """当前这一局的 subject 名单（自己除外，由 query_all 补在最前面）。

    与 log_match_info() 使用同一套智能窗口读取逻辑，保证轮询检测与正式查询完全一致。
    """
    return (log_match_info(log_path, n).get("subjects") or [])[:n]


def log_match_info(log_path, n=10, tail_bytes=0):
    """当前这一局名单 + 从日志里能直接看出的「本局英雄 / 场次 ID / 地图」线索。

    名单/分队的日志依据：
      * PREGAME 之后 0~10 秒内写入的 Subject 是队友，约 40~80 秒后写入的是对手；
      * 连续撞到同一批对手时，已缓存过显示名的对手不会再打 Subject 警告，但聊天在线状态
        仍会在进入对局时写下「No name found for incoming presence <Subject>」/
        「Notified to update friend `<Subject>`'s presence」；把它们按首次出现时间并入名单；
      * 组队好友（本地社交里已认识）不会触发「Subject had empty display name」，
        只会在 MMR_FetchPlayer 的 /mmr/v1/players/<uid> 查询里和「自己」成批出现。
        好友的 Subject 会在选人前被查出来，补进队伍最前面（选人阶段即可显示）。

    返回 dict：subjects / pregame_local / pregame_epoch / end_local / end_epoch /
              match_id / map_name / dodged / by_subject / spawn_by_name /
              self_subject / self_agent / early / late / party / team_of。
    """
    info = {"subjects": [], "pregame_local": "", "pregame_epoch": 0.0,
            "end_local": "", "end_epoch": 0.0, "match_id": "", "map_name": "", "dodged": False,
            "by_subject": {}, "spawn_by_name": {}, "self_subject": "", "self_agent": "",
            "early": [], "late": [], "party": [], "team_of": {}}
    txt = _read_log_text(log_path, tail_bytes)
    if not txt:
        return info

    gm2 = None
    for gm2 in GETPLAYER_RE.finditer(txt):
        pass
    if gm2 is not None:
        info["self_subject"] = gm2.group(1).lower()
    else:
        pm_self = None
        for pm_self in PARTY_PLAYER_RE.finditer(txt):
            pass
        if pm_self is not None:
            info["self_subject"] = pm_self.group(1).lower()

    m, _ls, le, t0raw = _last_pregame_boundary(txt)
    if t0raw is not None:
        try:
            info["pregame_local"] = (t0raw + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
            # 游戏日志时间戳是 UTC，直接转成 epoch 秒，不依赖运行机器的本地时区
            info["pregame_epoch"] = t0raw.replace(tzinfo=timezone.utc).timestamp()
        except Exception:
            pass
    if m is not None:
        seg = txt[le:]
    else:
        seg = txt
        # 没有选人记录时（训练场/旧日志）退回：取文件末尾最近 n 个不重复的 subject
        subs = [x.lower() for x in SUBJ_RE.findall(txt)]
        seen = []
        for s in reversed(subs):
            if s not in seen:
                seen.append(s)
            if len(seen) >= n:
                break
        info["subjects"] = list(reversed(seen))

    # 本局唯一 match_id：优先 CoreGame_FetchMatch / Pregame_GetMatch，排除延迟到达的上一局 RMS 推送
    if m is not None:
        cm_id = None
        for cm_id in COREGAME_MATCH_RE.finditer(seg):
            pass
        if cm_id is not None:
            info["match_id"] = cm_id.group(1).lower()
        else:
            pm_id = None
            for pm_id in PREGAME_MATCH_RE.finditer(seg):
                pass
            if pm_id is not None:
                info["match_id"] = pm_id.group(1).lower()
            else:
                for line in seg.splitlines():
                    if "LogRMSService" in line:
                        continue
                    fm = MATCH_URL_FALLBACK_RE.search(line)
                    if fm:
                        info["match_id"] = fm.group(1).lower()

    lm = None
    for lm in LOCK_RE.finditer(seg):
        pass
    if lm is not None:
        info["self_agent"] = AGENT_NAMES.get(lm.group(1).lower(), "")
    if not info["self_agent"]:
        cm = None
        for cm in CURCHAR_RE.finditer(seg):
            pass
        if cm is not None:
            info["self_agent"] = CODENAME_CN_LOW.get(cm.group(1).lower(), "")

    # 逐行解析 DisplayNameManager 的 Subject / GameName 记录，以及 Connection restored / 地图行
    seg_lines = seg.splitlines()
    ing_raw = None
    dodged = False
    for line in seg_lines:
        if "Loopstate changed" in line:
            if " to INGAME" in line and ing_raw is None:
                ing_raw = _log_line_dt(line)
            elif "PREGAME to MENUS" in line and ing_raw is None:
                dodged = True
    info["dodged"] = dodged
    # 本局结束时间（INGAME -> MENUS）：作为 matchId 缺失时的备用时间窗边界
    if t0raw is not None:
        for line in seg_lines:
            if "Loopstate changed" in line and "INGAME to MENUS" in line:
                end_raw = _log_line_dt(line)
                if end_raw is not None:
                    try:
                        info["end_local"] = (end_raw + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
                        info["end_epoch"] = end_raw.replace(tzinfo=timezone.utc).timestamp()
                    except Exception:
                        pass
                    break
    first = {}      # subject -> (行号, 距 PREGAME 的秒数)
    paired = {}     # subject -> [紧跟在它 Subject 行后面的 GameName]
    loose = []      # [(行号, GameName)]：前面没有紧挨着新 Subject 的刷新记录
    pending = None
    spawn_by_name = {}
    for i, line in enumerate(seg_lines):
        mm_map = MAP_LOAD_RE.search(line)
        if mm_map:
            raw_map = mm_map.group(1).strip()
            if raw_map.lower() not in NON_MATCH_MAPS:
                info["map_name"] = map_label(raw_map)
        sm = SUBJ_RE.search(line)
        if sm:
            s = sm.group(1).lower()
            if s not in first:
                dt = _log_line_dt(line)
                off = (dt - t0raw).total_seconds() if (dt and t0raw) else 0.0
                first[s] = (i, off)
            pending = s
            continue
        pm = PRESENCE_RE.search(line)
        if pm:
            s = pm.group(1).lower()
            if s not in first and s != info["self_subject"]:
                dt = _log_line_dt(line)
                off = (dt - t0raw).total_seconds() if (dt and t0raw) else 0.0
                # 只收「选人刚开始(<=10s，队友)」或「切入对局前后(-3s~+12s，双方)」的在线状态；
                # 对局中零散的好友上线/下线日志不算本局名单，避免把无关玩家当对手。
                ok_pres = off <= 10.0
                if not ok_pres and ing_raw is not None and dt is not None:
                    rel = (dt - ing_raw).total_seconds()
                    ok_pres = (-3.0 <= rel <= 12.0)
                if ok_pres:
                    first[s] = (i, off)
            continue
        gm = GAMENAME_RE.search(line)
        if gm:
            nm = gm.group(1).strip()
            if pending is not None:
                paired.setdefault(pending, []).append(nm)
                pending = None
            else:
                loose.append((i, nm))
            continue
        if "Connection restored player=" in line:
            pm = SPAWN_RE.search(line)
            sp = SPAWNED_RE.search(line)
            if pm and sp:
                cn = CODENAME_CN_LOW.get(sp.group(1).lower())
                nm = pm.group(1).strip().lower()
                if cn and nm:
                    spawn_by_name[nm] = cn

    by_subject = {}
    early = []
    late = []
    party = []
    if m is not None:
        ordered = sorted(first.keys(), key=lambda s: (first[s][1], first[s][0]))
        early = [s for s in ordered if first[s][1] <= TEAM_BATCH_GAP_SECONDS]
        late = [s for s in ordered if first[s][1] > TEAM_BATCH_GAP_SECONDS]

        def _collect_party(cur_early):
            if t0raw is None:
                return []
            missing = 4 - len(cur_early)
            if missing <= 0:
                return []
            cand = {}
            for mm in MMR_FETCH_RE.finditer(txt):
                ls2 = txt.rfind("\n", 0, mm.start()) + 1
                qdt = _log_line_dt(txt[ls2:ls2 + 40])
                if qdt is None:
                    continue
                u = mm.group(1).lower()
                if not u or u == info["self_subject"] or u in first:
                    continue
                gap = (t0raw - qdt).total_seconds()
                if 0 <= gap <= PARTY_LOOKBACK_SECONDS and (u not in cand or gap < cand[u]):
                    cand[u] = gap
            return sorted(cand.keys(), key=lambda u: cand[u])[:missing]

        if late:
            # 真正的对局：队友最多 4 人（自己之外），对手最多 5 人
            early = early[:4]
            late = late[:5]
            # ---- 对手英雄：Subject 块后紧跟的 GameName=英雄名（同名英雄可重复） ----
            for s in late:
                for nm in reversed(paired.get(s, [])):
                    if nm in AGENT_CN_SET:
                        by_subject[s] = nm
                        break
            # ---- 队友英雄：占位名（玩家N）逐步刷新成英雄名 / 或直接就是英雄名 ----
            placeholder_of = {}
            for s in early:
                for nm in paired.get(s, []):
                    if nm in AGENT_CN_SET:
                        by_subject[s] = nm
                    if PLACEHOLDER_NAME_RE.match(nm):
                        placeholder_of[nm] = s
            active = []
            for _i, nm in loose:
                if PLACEHOLDER_NAME_RE.match(nm) and nm not in active:
                    active.append(nm)
            plist = sorted(active, key=lambda p: int(PLACEHOLDER_NAME_RE.match(p).group(1)))
            resolved = False
            k = len(plist)
            for P in plist:
                occ = [j for j, (_i, nm) in enumerate(loose) if nm == P]
                if not occ or P not in placeholder_of:
                    continue
                lj = occ[-1]
                cand = loose[lj + k][1] if lj + k < len(loose) else ""
                if cand not in AGENT_CN_SET:
                    cand = ""
                    for _i, nm in loose[lj + 1:]:
                        if nm in AGENT_CN_SET:
                            cand = nm
                            break
                if cand:
                    by_subject[placeholder_of[P]] = cand
                    resolved = True
            if not resolved and early:
                # 占位名一次都没单独刷新、直接刷成英雄名的少数对局：
                # 未配对的英雄名只有一种时，归给占位号最大的那个队友。
                loose_agents = Counter(nm for _i, nm in loose if nm in AGENT_CN_SET)
                if len(loose_agents) == 1:
                    nm = next(iter(loose_agents))
                    ph_sub = []
                    for s in early:
                        for nm2 in paired.get(s, []):
                            pm2 = PLACEHOLDER_NAME_RE.match(nm2)
                            if pm2:
                                ph_sub.append((int(pm2.group(1)), s))
                    if ph_sub:
                        ph_sub.sort()
                        by_subject[ph_sub[-1][1]] = nm
            party = _collect_party(early)
            info["subjects"] = (party + early + late)[:n]
        else:
            # 选人阶段（尚未切 INGAME，对手名单还没写入）：未秒退时同样补齐组队好友
            early = early[:4]
            if not dodged:
                party = _collect_party(early)
            info["subjects"] = (party + early)[:n]

        team_of = {}
        if info["self_subject"]:
            team_of[info["self_subject"]] = 0
        for s in party:
            team_of[s] = 0
        for s in early:
            team_of[s] = 0
        for s in late:
            team_of[s] = 1
        info["early"] = early
        info["late"] = late
        info["party"] = party
        info["team_of"] = team_of

    info["by_subject"] = by_subject
    info["spawn_by_name"] = spawn_by_name
    return info


def load_live_match(pregame_local="", pregame_epoch=0.0, match_id=""):
    """读取 bridge_addon 抓到的本局选人/对局匹配数据（match_live.json）。

    返回 {subject: {"agent": 中文英雄名, "team": "Blue"/"Red"/"", "ally": True/False/None}}
    优先按 match_id 精确校验，其次按选人开始时间（pregame_epoch / pregame_local，提前 15 秒容差）过滤。
    """
    try:
        obj = json.loads(LIVE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(obj, dict):
        return {}
    try:
        ts = float(obj.get("ts") or 0)
    except Exception:
        ts = 0.0
    want_mid = _norm_id(match_id)
    got_mid = _norm_id(obj.get("match_id") or "")
    if want_mid and got_mid:
        if want_mid != got_mid:
            return {}
        if ts and ts < time.time() - 6 * 3600:
            return {}
    else:
        t0 = 0.0
        try:
            if pregame_epoch and float(pregame_epoch) > 0:
                t0 = float(pregame_epoch)
            elif pregame_local:
                t0 = time.mktime(time.strptime(pregame_local, "%Y-%m-%d %H:%M:%S"))
        except Exception:
            t0 = 0.0
        if t0 > 0:
            if ts < t0 - 15:
                return {}
        elif ts < time.time() - 4 * 3600:
            return {}
    players = obj.get("players") or {}
    if not isinstance(players, dict):
        return {}
    out = {}
    for s, e in players.items():
        if not isinstance(e, dict):
            continue
        cid = str(e.get("character_id") or "").strip().lower()
        out[str(s).lower()] = {
            "agent": AGENT_NAMES.get(cid, ""),
            "team": str(e.get("team") or ""),
            "ally": e.get("ally") if isinstance(e.get("ally"), bool) else None,
        }
    return out


# --------------------------------------------------------------------------- registry helpers
def _reg_open(key_path, access=winreg.KEY_ALL_ACCESS):
    return winreg.OpenKey(HKCU, key_path, 0, access)


def _reg_query(name, default=None):
    try:
        with _reg_open(INET_KEY, winreg.KEY_READ) as k:
            return winreg.QueryValueEx(k, name)[0]
    except Exception:
        return default


def _reg_set(name, kind, value):
    with _reg_open(INET_KEY) as k:
        winreg.SetValueEx(k, name, 0, kind, value)


def _reg_delete(name):
    try:
        with _reg_open(INET_KEY) as k:
            winreg.DeleteValue(k, name)
    except Exception:
        pass


def _reg_del_tree(sub):
    try:
        with _reg_open(sub) as k:
            while True:
                try:
                    child = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _reg_del_tree(sub + "\\" + child)
    except Exception:
        pass
    try:
        winreg.DeleteKey(HKCU, sub)
    except Exception:
        pass


def _wininet_refresh():
    try:
        ctypes.windll.wininet.InternetSetOptionW(None, 39, None, 0)  # SETTINGS_CHANGED
        ctypes.windll.wininet.InternetSetOptionW(None, 37, None, 0)  # REFRESH
    except Exception:
        pass


def _sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_runner():
    """把当前 exe 复制一份到 %LOCALAPPDATA%\\ValorantCNLive\\runner\\。

    打包成单文件 exe 后，数据桥的 --mitmdump 子进程默认直接启动 sys.executable。
    但 exe 运行期间如果被移动、重命名或被安全软件隔离，原路径就消失了，
    子进程会报 [WinError 2] 系统找不到指定的文件。启动时先缓存一份到固定位置，
    之后始终用缓存副本拉起子进程，原 exe 怎么移动都不受影响。
    """
    if not FROZEN:
        return None
    src = Path(sys.executable)
    try:
        RUNNER_DIR.mkdir(parents=True, exist_ok=True)
        src_ok = src.exists()
        src_sha = _sha256_file(src) if src_ok else None
        if src_ok and RUNNER_EXE.exists():
            try:
                if (RUNNER_EXE.stat().st_size == src.stat().st_size and
                        RUNNER_SHA.read_text(encoding="ascii").strip() == src_sha):
                    return RUNNER_EXE
            except Exception:
                pass
        if not src_ok:
            # 原 exe 已经不在（启动前就被移走/隔离），只能用旧缓存（若恰好同版本）
            return RUNNER_EXE if RUNNER_EXE.exists() else None
        tmp = RUNNER_DIR / ("runner.%d.tmp" % os.getpid())
        shutil.copyfile(src, tmp)
        os.replace(tmp, RUNNER_EXE)
        try:
            RUNNER_SHA.write_text(src_sha, encoding="ascii")
        except Exception:
            pass
        return RUNNER_EXE
    except Exception:
        try:
            return RUNNER_EXE if RUNNER_EXE.exists() else None
        except Exception:
            return None


# --------------------------------------------------------------------------- bridge
class Bridge:
    """管理 mitmproxy + 系统代理 + CA 证书 + 与页面内 JS agent 的通信。"""

    def __init__(self, log=print):
        self.log = log
        self.proc = None
        self.proxy_port = PROXY_PORT
        self._sink_pos = 0
        self._sink_buf = b""
        self._season_cache = None     # (ts, sid, season_name)
        self._me_cache = None         # (ts, role_info_dict)
        self._player_cache = {}       # (sid, subject) -> (ts, role_dict, rep_dict, recent_dict)
        self.state = "idle"   # idle | waiting | connected
        for d in (DATA_DIR, RUNTIME_DIR, CONF_DIR):
            d.mkdir(parents=True, exist_ok=True)

    # ---- leftover cleanup (crash recovery) ----
    def cleanup_leftover(self):
        c = cfg_load()
        snap = c.get("proxy_snapshot")
        prev_port = int(c.get("last_proxy_port") or PROXY_PORT)
        if snap:
            self.restore_proxy()
            self.log("已恢复上次残留的系统代理设置")
        self.remove_ca()
        if self._port_open(prev_port):
            self._kill_own_port_owner(prev_port)

    # ---- mitmproxy ----
    def _port_open(self, port=None):
        p = int(port or self.proxy_port)
        try:
            with socket.create_connection(("127.0.0.1", p), 0.25):
                return True
        except Exception:
            return False

    @staticmethod
    def _pick_free_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    @staticmethod
    def _rotate_log(path, max_bytes=MITM_LOG_MAX_BYTES):
        try:
            p = Path(path)
            if p.exists() and p.stat().st_size > max_bytes:
                bak = p.with_suffix(p.suffix + ".old")
                try:
                    os.replace(p, bak)
                except Exception:
                    p.write_bytes(b"")
        except Exception:
            pass

    def _kill_own_port_owner(self, port=None):
        """仅当监听端口属于本程序残留的 mitmdump/ValorantCNLive 时才结束它；绝不误杀其他软件。"""
        p = int(port or self.proxy_port)
        try:
            ps = (
                "$pid0 = (Get-NetTCPConnection -State Listen -LocalPort %d -ErrorAction SilentlyContinue "
                "| Select-Object -First 1).OwningProcess; "
                "if ($pid0) { "
                "$pr = Get-CimInstance Win32_Process -Filter \"ProcessId=$pid0\" -ErrorAction SilentlyContinue; "
                "if ($pr) { Write-Output ($pid0.ToString() + '|' + $pr.Name + '|' + $pr.CommandLine) } }"
                % p
            )
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, creationflags=NO_WINDOW, timeout=8).stdout.strip()
            if not out or "|" not in out:
                return False
            parts = out.split("|", 2)
            pid_s = parts[0].strip()
            name = (parts[1] if len(parts) > 1 else "").strip().lower()
            cmd = (parts[2] if len(parts) > 2 else "").strip().lower()
            is_ours = (
                name in ("mitmdump.exe", "valorantcnlive.exe", "valorantcnlive.runner.exe")
                or ("--mitmdump" in cmd)
                or ("bridge_addon.py" in cmd)
            )
            if is_ours and pid_s.isdigit():
                subprocess.run(["taskkill", "/PID", pid_s, "/T", "/F"],
                               capture_output=True, creationflags=NO_WINDOW, timeout=8)
                return True
        except Exception:
            pass
        return False

    def start_mitm(self):
        if not FROZEN and not MITMDUMP.exists():
            raise RuntimeError("未安装运行环境，请先双击 install.bat（需要联网，约 1 分钟）")
        if not ADDON_FILE.exists():
            raise RuntimeError("缺少 bridge_addon.py（应与本程序同目录）")
        self.proxy_port = PROXY_PORT
        if self._port_open(self.proxy_port):
            if self._kill_own_port_owner(self.proxy_port):
                time.sleep(0.8)
            if self._port_open(self.proxy_port):
                self.proxy_port = self._pick_free_port()
                self.log("端口 %d 已被其他软件占用，自动改用本机空闲端口 %d" % (PROXY_PORT, self.proxy_port))
        try:
            (RUNTIME_DIR / "sink.jsonl").write_bytes(b"")
            (RUNTIME_DIR / "cmd.json").write_text("null", encoding="utf-8")
            if (RUNTIME_DIR / "agent_seen.txt").exists():
                (RUNTIME_DIR / "agent_seen.txt").unlink()
        except Exception:
            pass
        self._sink_pos = 0
        self._sink_buf = b""
        self._rotate_log(DATA_DIR / "mitm.out.log")
        self._rotate_log(DATA_DIR / "mitm.err.log")
        env = os.environ.copy()
        env["VACNL_DATA_DIR"] = str(RUNTIME_DIR)
        env["VACNL_MITM_LOG"] = str(DATA_DIR / "mitm.out.log")
        common = [
            "--listen-host", "127.0.0.1",
            "-p", str(self.proxy_port),
            "--set", "confdir=%s" % CONF_DIR,
            "-s", str(ADDON_FILE),
            "--set", "connection_strategy=lazy",
        ]
        for pat in MITM_ALLOW_HOSTS:
            common += ["--allow-hosts", pat]
        if FROZEN:
            # 同一个 exe 以 --mitmdump 模式再起一个子进程来跑 mitmproxy；
            # 优先用启动时缓存好的副本（原 exe 被移动/删除也能正常拉起）
            runner = ensure_runner()
            exe_for_child = str(runner) if runner is not None else sys.executable
            args = [exe_for_child, "--mitmdump"] + common
        else:
            args = [str(MITMDUMP)] + common
        with open(DATA_DIR / "mitm.out.log", "ab") as out, open(DATA_DIR / "mitm.err.log", "ab") as err:
            try:
                self.proc = subprocess.Popen(args, env=env, stdout=out, stderr=err,
                                             creationflags=NO_WINDOW if os.name == "nt" else 0)
            except OSError as e:
                if FROZEN and args[0] != sys.executable and Path(sys.executable).exists():
                    # 缓存副本启动失败时退回原 exe 路径
                    args[0] = sys.executable
                    self.proc = subprocess.Popen(args, env=env, stdout=out, stderr=err,
                                                 creationflags=NO_WINDOW if os.name == "nt" else 0)
                else:
                    raise RuntimeError("启动数据桥失败（%s）。程序文件可能被移动或删除，请重新打开程序。" % e)
        t0 = time.time()
        while time.time() - t0 < 25:
            if self.proc.poll() is not None:
                raise RuntimeError("mitmdump 启动失败，详见 %s" % (DATA_DIR / "mitm.err.log"))
            if self._port_open(self.proxy_port):
                break
            time.sleep(0.3)
        else:
            raise RuntimeError("mitmdump 端口未就绪")
        # 等 CA 文件生成
        t0 = time.time()
        while time.time() - t0 < 10 and not (CONF_DIR / "mitmproxy-ca-cert.cer").exists():
            time.sleep(0.3)
        c = cfg_load()
        c["last_proxy_port"] = self.proxy_port
        cfg_save(c)
        self.log("代理桥已启动 (127.0.0.1:%d，仅本机回环 + 域名白名单解密)" % self.proxy_port)

    # ---- CA cert ----
    def _ca_thumb(self):
        pem = (CONF_DIR / "mitmproxy-ca-cert.pem").read_text(encoding="ascii", errors="ignore")
        b64 = "".join(l.strip() for l in pem.splitlines() if l.strip() and not l.startswith("-----"))
        return hashlib.sha1(base64.b64decode(b64)).hexdigest().upper()

    def install_ca(self):
        cer = CONF_DIR / "mitmproxy-ca-cert.cer"
        subprocess.run(["certutil.exe", "-user", "-addstore", "Root", str(cer)],
                       capture_output=True, creationflags=NO_WINDOW)

    def remove_ca(self):
        try:
            thumb = self._ca_thumb()
        except Exception:
            return
        _reg_del_tree(CERT_ROOT_KEY + "\\" + thumb)

    # ---- system proxy ----
    def set_proxy_on(self):
        c = cfg_load()
        if not c.get("proxy_snapshot"):
            c["proxy_snapshot"] = {
                "ProxyEnable": _reg_query("ProxyEnable", 0),
                "ProxyServer": _reg_query("ProxyServer", None),
                "ProxyOverride": _reg_query("ProxyOverride", None),
                "AutoConfigURL": _reg_query("AutoConfigURL", None),
            }
            cfg_save(c)
        # 若用户原本开了 PAC 自动代理脚本，临时移除以免覆盖 ProxyServer（退出时按快照还原）
        _reg_delete("AutoConfigURL")
        _reg_set("ProxyEnable", winreg.REG_DWORD, 1)
        _reg_set("ProxyServer", winreg.REG_SZ, "127.0.0.1:%d" % self.proxy_port)
        _reg_set("ProxyOverride", winreg.REG_SZ,
                 "localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;172.20.*;172.21.*;"
                 "172.22.*;172.23.*;172.24.*;172.25.*;172.26.*;172.27.*;172.28.*;172.29.*;"
                 "172.30.*;172.31.*;192.168.*;<local>")
        _wininet_refresh()
        self.log("系统代理已指向 127.0.0.1:%d（退出/断开时自动还原）" % self.proxy_port)

    def restore_proxy(self):
        c = cfg_load()
        snap = c.pop("proxy_snapshot", None)
        if not snap:
            return
        _reg_set("ProxyEnable", winreg.REG_DWORD, int(snap.get("ProxyEnable") or 0))
        for name, kind in (("ProxyServer", winreg.REG_SZ), ("ProxyOverride", winreg.REG_SZ),
                           ("AutoConfigURL", winreg.REG_SZ)):
            v = snap.get(name)
            if v is None:
                _reg_delete(name)
            else:
                _reg_set(name, kind, v)
        cfg_save(c)
        _wininet_refresh()
        self.log("系统代理已还原")

    # ---- agent handshake ----
    def wait_agent(self, since, timeout=300, stop_flag=None):
        """等到页面里的 /__agent.js 开始轮询（agent_seen.txt 被刷新且比 since 新）。"""
        seen = RUNTIME_DIR / "agent_seen.txt"
        t0 = time.time()
        while time.time() - t0 < timeout:
            if stop_flag is not None and stop_flag():
                return False
            if self.proc is not None and self.proc.poll() is not None:
                return False
            try:
                if seen.exists() and seen.stat().st_mtime > since:
                    return True
            except Exception:
                pass
            time.sleep(0.15)
        return False

    # ---- in-page batch call ----
    def _clear_cmd_if(self, rid):
        cmd_file = RUNTIME_DIR / "cmd.json"
        try:
            if cmd_file.exists():
                cur = json.loads(cmd_file.read_text(encoding="utf-8") or "null")
                if isinstance(cur, dict) and cur.get("id") == rid:
                    tmp = RUNTIME_DIR / "cmd.json.tmp"
                    tmp.write_text("null", encoding="utf-8")
                    os.replace(tmp, cmd_file)
        except Exception:
            pass

    def batch(self, items, timeout=90, stop_flag=None):
        rid = uuid.uuid4().hex[:10]
        cmd = {"id": rid, "type": "batch", "items": items}
        tmp = RUNTIME_DIR / "cmd.json.tmp"
        tmp.write_text(json.dumps(cmd, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, RUNTIME_DIR / "cmd.json")
        sink = RUNTIME_DIR / "sink.jsonl"
        t0 = time.time()
        try:
            while time.time() - t0 < timeout:
                if stop_flag is not None and stop_flag():
                    return None
                if self.proc is not None and self.proc.poll() is not None:
                    return None
                try:
                    if sink.exists():
                        with open(sink, "rb") as f:
                            f.seek(self._sink_pos)
                            data = f.read()
                        if data:
                            self._sink_pos += len(data)
                            self._sink_buf += data
                            while b"\n" in self._sink_buf:
                                line, self._sink_buf = self._sink_buf.split(b"\n", 1)
                                line = line.strip()
                                if not line:
                                    continue
                                try:
                                    o = json.loads(line)
                                except Exception:
                                    continue
                                if o.get("id") == rid:
                                    return o
                except Exception:
                    pass
                time.sleep(0.05)
            return None
        finally:
            self._clear_cmd_if(rid)

    def call(self, url, body, timeout=30, stop_flag=None):
        r = self.batch([{"url": url, "body": body}], timeout=timeout, stop_flag=stop_flag)
        if not r or not r.get("results"):
            return None
        try:
            return json.loads(r["results"][0].get("text") or "{}")
        except Exception:
            return None

    # ---- 本局英雄：从各玩家近期对局里找出「这一局」 ----
    @staticmethod
    def _battle_key(b, pregame_local, end_local=""):
        """给一条近期战绩生成「是否属于本局」的标识（matchId 不可用时的时间窗兜底）。"""
        t = (b.get("dtEventTime") or "").strip()
        done = b.get("isCompleted")
        live = done is False or done == 0 or str(done).lower() in ("0", "false")
        if live and not t:
            return "__live__"
        if not t:
            return ""
        if pregame_local and t < pregame_local:
            return ""          # 结束时间早于本局选人开始 -> 是上一局
        if end_local:
            try:
                t_dt = datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S")
                end_dt = datetime.strptime(end_local[:19], "%Y-%m-%d %H:%M:%S")
                if t_dt > end_dt + timedelta(minutes=10):
                    return ""  # 晚于本局结束 -> 是之后打的下一局
            except Exception:
                pass
        return t

    @classmethod
    def _pick_match_key(cls, raw_battles, pregame_local, end_local=""):
        cnt = {}
        for bs in raw_battles:
            seen = set()
            for b in bs:
                key = cls._battle_key(b, pregame_local, end_local)
                if key and key not in seen:
                    seen.add(key)
                    cnt[key] = cnt.get(key, 0) + 1
        if not cnt:
            return None
        keys = [k for k, c in cnt.items() if c >= 3]  # 至少 3 名玩家都有这局才认定为「本局」
        if not keys:
            return None
        return min(keys, key=lambda k: (0 if k == "__live__" else 1, k))

    def _get_season(self, stop_flag=None):
        now = time.time()
        if self._season_cache and now - self._season_cache[0] < 6 * 3600 and self._season_cache[1]:
            return self._season_cache[1], self._season_cache[2]
        base = {}
        for attempt in range(3):
            if stop_flag and stop_flag():
                break
            if attempt > 0:
                time.sleep(0.35 * attempt)
            base = self.call(URL_PXY + "GetSeasons", {"from_src": SRC}, stop_flag=stop_flag) or {}
            if base.get("current_chapter_id"):
                break
        sid = base.get("current_chapter_id") or ""
        season_name = ""
        for s in base.get("seasons", []):
            if s.get("current") == 1:
                season_name = s.get("name", "")
        if sid:
            self._season_cache = (now, sid, season_name)
        else:
            season_name = ""
        return sid, season_name

    @staticmethod
    def _live_teams_map(live_raw, my_subject):
        """从抓包 live_raw 提取官方分队映射 {subject: 0|1}。"""
        out = {}
        if not live_raw:
            return out
        self_team_id = (live_raw.get(my_subject) or {}).get("team") or ""
        for s, e in live_raw.items():
            if not isinstance(e, dict):
                continue
            if e.get("ally") is True:
                out[s] = 0
            elif e.get("ally") is False:
                out[s] = 1
            else:
                t = e.get("team") or ""
                if t and self_team_id:
                    out[s] = 0 if t == self_team_id else 1
        return out

    @classmethod
    def patch_match_inplace(cls, data, linfo, live_raw):
        """同一局名单未变时，零接口开销地把最新日志/抓包里的英雄、分队与地图补进当前结果。"""
        if not data or not data.get("players"):
            return False
        players = data["players"]
        linfo = linfo or {}
        live_raw = live_raw or {}
        hints = linfo.get("by_subject") or {}
        spawn_map = linfo.get("spawn_by_name") or {}
        my_subject = (data.get("self_subject") or linfo.get("self_subject") or "").lower()
        live_teams = cls._live_teams_map(live_raw, my_subject)

        before = (
            data.get("map_name") or "",
            bool(data.get("live_active")),
            [(p["subject"], p.get("team"), p.get("agent_now") or "", p.get("agent_src") or "") for p in players],
        )

        # 1) 如有抓包官方分队，更新分队
        for p in players:
            if p["subject"] in live_teams:
                p["team"] = live_teams[p["subject"]]

        # 2) 按可靠优先级重新分配本局英雄（自己锁定 > 抓包 > 已有同场战绩 > 日志线索），同队唯一
        cands = []
        for p in players:
            m = p.get("match") if p.get("agent_src") == "match" else None
            an_live = (live_raw.get(p["subject"]) or {}).get("agent") or ""
            hint = hints.get(p["subject"]) or ""
            if not hint:
                base_name = (p.get("name") or "").split("#")[0].strip().lower()
                hint = spawn_map.get(base_name, "")
            self_log = ""
            if p.get("self") and linfo.get("self_subject") and linfo.get("self_subject") == p["subject"]:
                self_log = linfo.get("self_agent") or ""
            cands.append({"m": m, "live": an_live, "log": hint, "self": self_log})
            p["agent_now"] = ""
            p["agent_src"] = ""

        used = {}

        def _take(i, agent, src, meta=None):
            p = players[i]
            a = (agent or "").strip()
            if not a:
                return False
            u = used.setdefault(p["team"], set())
            if a in u:
                return False
            u.add(a)
            p["agent_now"] = a
            p["agent_src"] = src
            if meta:
                p["match"] = meta
            return True

        for i, p in enumerate(players):
            if p.get("self"):
                _take(i, cands[i]["self"], "log")
        for i, p in enumerate(players):
            if not p.get("agent_now"):
                _take(i, cands[i]["live"], "live")
        for i, p in enumerate(players):
            if not p.get("agent_now"):
                _take(i, (cands[i]["m"] or {}).get("agent", ""), "match", cands[i]["m"])
        for i, p in enumerate(players):
            if not p.get("agent_now"):
                _take(i, cands[i]["log"], "log")

        if linfo.get("map_name"):
            data["map_name"] = linfo["map_name"]
        if live_raw:
            data["live_active"] = True
        players.sort(key=lambda p: (p["team"], 0 if p["self"] else 1, -(p["acs"] or 0)))

        after = (
            data.get("map_name") or "",
            bool(data.get("live_active")),
            [(p["subject"], p.get("team"), p.get("agent_now") or "", p.get("agent_src") or "") for p in players],
        )
        if after != before:
            data["fetched_at"] = time.time()
            return True
        return False

    @staticmethod
    def _parse_battle_ts(dt_str):
        s = str(dt_str or "").strip()
        if len(s) < 19:
            return 0.0
        try:
            return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").timestamp()
        except Exception:
            return 0.0

    @classmethod
    def _assign_squads(cls, players, raw_battles, linfo=None):
        """基于同队玩家在 GetRecentBattles 中共享的 partyId（以及蓝方日志组队好友）识别车队。"""
        n = len(players)
        if n == 0:
            return
        # 以本局所有近期战绩中最新时间戳为基准（兼容实盘与历史日志回放），过滤超过 48 小时的陈旧记录
        ref_ts = 0.0
        for bs in raw_battles:
            for b in (bs or []):
                ts = cls._parse_battle_ts(b.get("dtEventTime"))
                if ts > ref_ts:
                    ref_ts = ts

        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        # 1) 同队共享有效 partyId（Riot/WeGame 在同一车队房间内连打多把会保持相同 partyId）
        by_team_pid = {}   # (team, partyId) -> [idx, ...]
        player_mid_pid = []
        for i, p in enumerate(players):
            team = p.get("team", 0)
            mp = {}
            seen_pids = set()
            for b in (raw_battles[i] if i < len(raw_battles) else []) or []:
                pid = str(b.get("partyId") or "").strip().lower()
                if not pid or len(pid) < 8 or not pid.replace("-", "").strip("0"):
                    continue
                mid = _norm_id(b.get("matchId") or "")
                if mid:
                    mp[mid] = pid
                ts = cls._parse_battle_ts(b.get("dtEventTime"))
                if ref_ts > 0 and ts > 0 and abs(ref_ts - ts) > 48 * 3600:
                    continue
                if pid not in seen_pids:
                    seen_pids.add(pid)
                    by_team_pid.setdefault((team, pid), []).append(i)
            player_mid_pid.append(mp)

        for idxs in by_team_pid.values():
            if len(idxs) >= 2:
                first_i = idxs[0]
                for other_i in idxs[1:]:
                    union(first_i, other_i)

        # 2) 蓝方日志中由 MMR_FetchPlayer 识别出的组队好友（补齐 0 场新号没有 partyId 的情况）
        party_subs = set(str(x).lower() for x in ((linfo or {}).get("party") or []) if x)
        if party_subs:
            self_idx = next((i for i, p in enumerate(players) if p.get("self") and p.get("team") == 0), None)
            if self_idx is not None:
                self_mp = player_mid_pid[self_idx]
                for i, p in enumerate(players):
                    if i == self_idx or p.get("team") != 0 or p["subject"] not in party_subs:
                        continue
                    other_mp = player_mid_pid[i]
                    conflict = any(mid in other_mp and other_mp[mid] != spid for mid, spid in self_mp.items())
                    if not conflict:
                        union(self_idx, i)

        # 3) 按队伍聚合连通分量（>=2 人记为车队；同队有多个相同人数车队时加 A/B 区分）
        size_names = {2: "双排", 3: "三排", 4: "四排", 5: "五排"}
        for p in players:
            p["squad_id"] = 0
            p["squad_size"] = 1
            p["squad_label"] = ""
            p["squad_mates"] = []

        for team in (0, 1):
            comps = {}
            for i, p in enumerate(players):
                if p.get("team") != team:
                    continue
                comps.setdefault(find(i), []).append(i)
            squads = [idxs for idxs in comps.values() if len(idxs) >= 2]
            if not squads:
                continue
            squads.sort(key=lambda idxs: (-len(idxs), -max(float(players[j].get("acs") or 0) for j in idxs)))
            size_counts = Counter(len(idxs) for idxs in squads)
            size_seen = {}
            letters = "ABCD"
            for sq_num, idxs in enumerate(squads, 1):
                sz = len(idxs)
                base_lbl = size_names.get(sz, "%d排" % sz)
                if size_counts[sz] > 1:
                    k = size_seen.get(sz, 0)
                    size_seen[sz] = k + 1
                    lbl = base_lbl + (letters[k] if k < len(letters) else str(k + 1))
                else:
                    lbl = base_lbl
                names = [players[j].get("name") or "" for j in idxs]
                for j in idxs:
                    players[j]["squad_id"] = sq_num
                    players[j]["squad_size"] = sz
                    players[j]["squad_label"] = lbl
                    players[j]["squad_mates"] = [nm for nm in names if nm and nm != players[j].get("name")]

    @staticmethod
    def _compute_player_tags(p):
        """生成高价值局内提示标签（最多 2 个，避免刷屏）。"""
        tags = []
        lv = p.get("level")
        games = int(p.get("games") or 0)
        kd = float(p.get("kd") or 0)
        acs = float(p.get("acs") or 0)
        wr = float(p.get("winrate") or 0)

        is_smurf = False
        if lv is not None and 0 < int(lv) <= 40:
            if ((games >= 3 and kd >= 1.50)
                    or (games >= 3 and acs >= 320 and kd >= 1.25)
                    or (games >= 2 and kd >= 1.80)):
                is_smurf = True
                acs_s = (" / ACS %.0f" % acs) if acs > 0 else ""
                tags.append({
                    "k": "smurf", "t": "炸鱼",
                    "tip": "低等级（%d 级）高数据（KD %.2f%s），疑似小号" % (int(lv), kd, acs_s),
                })

        if not is_smurf and games >= 8 and ((kd >= 1.40 and acs >= 260) or (acs >= 320 and kd >= 1.25) or kd >= 1.55):
            acs_s = (" / ACS %.0f" % acs) if acs > 0 else ""
            tags.append({
                "k": "carry", "t": "大哥",
                "tip": "赛季核心输出（KD %.2f%s）" % (kd, acs_s),
            })

        recent = p.get("recent") or []
        if len(recent) >= 2:
            w_streak = 0
            for b in recent:
                if b.get("won"):
                    w_streak += 1
                else:
                    break
            l_streak = 0
            if w_streak == 0:
                for b in recent:
                    if not b.get("won"):
                        l_streak += 1
                    else:
                        break
            if w_streak >= 3:
                tags.append({"k": "hot", "t": "%d连胜" % w_streak, "tip": "近期 %d 连胜，手感火热" % w_streak})
            elif w_streak == 2 and len(recent) == 2 and (wr >= 0.55 or kd >= 1.20):
                tags.append({"k": "hot", "t": "连胜", "tip": "近期 2 场全胜，状态出色"})
            elif l_streak >= 3:
                tags.append({"k": "cold", "t": "%d连败" % l_streak, "tip": "近期 %d 连败，状态低迷" % l_streak})
            elif l_streak == 2 and len(recent) == 2 and (wr < 0.48 or kd < 0.90):
                tags.append({"k": "cold", "t": "连败", "tip": "近期 2 场连败，状态偏低"})

        return tags[:2]

    # ---- high level query ----
    def query_all(self, subjects, progress=None, log_info=None, stop_flag=None, force_refresh=False):
        def pr(m):
            if progress:
                progress(m)
        linfo = log_info or {}
        pregame_local = linfo.get("pregame_local") or ""
        end_local = linfo.get("end_local") or ""
        log_match_id = _norm_id(linfo.get("match_id") or "")
        hints = linfo.get("by_subject") or {}
        spawn_map = linfo.get("spawn_by_name") or {}

        # 基础信息（缓存当前幕，若获取失败直接中止，绝不带空 sid 查出全员空白战绩）
        sid, season_name = self._get_season(stop_flag=stop_flag)
        if stop_flag and stop_flag():
            raise RuntimeError("已取消查询")
        if not sid:
            raise RuntimeError("获取当前赛季信息失败（WeGame 页面可能暂时无响应，请刷新 WeGame 页面后重试）")

        # 优先取游戏日志里的 self_subject，避免 WeGame 与游戏客户端登录不同账号时串成 11 人
        my_subject = (linfo.get("self_subject") or "").strip().lower()
        if not my_subject:
            now = time.time()
            if self._me_cache and now - self._me_cache[0] < 600:
                my_subject = (self._me_cache[1].get("subject") or "").strip().lower()
            else:
                me = self.call(URL_VAL + "GetRoleInfo", {"from_src": SRC}, stop_flag=stop_flag) or {}
                if not ((me.get("role_info") or {}).get("subject")) and not (stop_flag and stop_flag()):
                    time.sleep(0.25)
                    me = self.call(URL_VAL + "GetRoleInfo", {"from_src": SRC}, stop_flag=stop_flag) or me
                ri = me.get("role_info") or {}
                if ri.get("subject"):
                    self._me_cache = (now, ri)
                    my_subject = str(ri["subject"]).strip().lower()

        # 选人阶段边界之后的名单不含“自己”，补在最前面
        uniq = []
        for x in subjects:
            xl = str(x or "").strip().lower()
            if xl and xl not in uniq:
                uniq.append(xl)
        subjects = uniq
        if my_subject and my_subject not in subjects:
            subjects = [my_subject] + subjects

        # 游戏客户端自己的选人/对局接口抓包（match_live.json）：最准的本局英雄/分队/名单来源。
        live_raw = load_live_match(pregame_local, linfo.get("pregame_epoch") or 0.0, match_id=linfo.get("match_id") or "")
        live_team_of = {}
        if live_raw and (log_match_id or any(s in live_raw for s in subjects) or not subjects):
            live_team_of = self._live_teams_map(live_raw, my_subject)
            if len(live_raw) >= 8:
                # core-game 官方全员抓包（>=8 人）：直接以官方名单为准，剔除日志里任何误补的旧好友/噪声
                ordered_live = []
                if my_subject and my_subject in live_raw:
                    ordered_live.append(my_subject)
                for s in live_raw:
                    if s not in ordered_live:
                        ordered_live.append(s)
                subjects = ordered_live[:10]
            else:
                # pregame 抓包（通常 5 名我方队员）：剔除不在抓包里的误补旧好友，并补齐缺漏队友
                if len(live_raw) >= 4:
                    party_set = set(str(x).lower() for x in (linfo.get("party") or []))
                    subjects = [s for s in subjects if (s in live_raw or s not in party_set)]
                for s in live_raw:
                    if s not in subjects and len(subjects) < 10 and (s in live_team_of or not live_team_of):
                        subjects.append(s)
        else:
            live_raw = {}
        pr("当前幕: %s (%s)" % (season_name or "?", sid))

        # 每人 3 个接口（GetBattleReport 已包含 damageAvg=回合均伤，省去冗余的 GetRadarInfo）
        # 自动刷新时优先复用本机短期缓存（8 分钟内完整成功的玩家），仅查询新面孔；手动点击「刷新数据」时全量重查
        PER = 3
        now_ts = time.time()
        if len(self._player_cache) > 120:
            for ck in list(self._player_cache.keys()):
                if ck[0] != sid or now_ts - self._player_cache[ck][0] > PLAYER_CACHE_TTL:
                    self._player_cache.pop(ck, None)

        raw_by_subj = {}   # subject -> (role_resp, rep_resp, recent_resp)
        miss_subjects = []
        cache_hits = 0
        for s in subjects:
            entry = None if force_refresh else self._player_cache.get((sid, s))
            if entry and (now_ts - entry[0] <= PLAYER_CACHE_TTL):
                raw_by_subj[s] = (entry[1], entry[2], entry[3])
                cache_hits += 1
            else:
                miss_subjects.append(s)

        if miss_subjects:
            items = []
            for s in miss_subjects:
                items.append({"url": URL_VAL + "GetRoleInfo", "body": {"from_src": SRC, "subject": s}})
                items.append({"url": URL_VAL + "GetBattleReport",
                              "body": {"sid": sid, "queueID": "255", "subject": s, "from_src": SRC}})
                items.append({"url": URL_VAL + "GetRecentBattles", "body": {"from_src": SRC, "subject": s}})
            r = self.batch(items, timeout=45, stop_flag=stop_flag)
            if stop_flag and stop_flag():
                raise RuntimeError("已取消查询")
            if not r or not r.get("results"):
                raise RuntimeError("WeGame 页面没有响应（连接可能已超时，请刷新 WeGame 页面后重试）")
            res = list(r["results"])
            while len(res) < len(items):
                res.append({})

            def _item_ok(idx):
                row = res[idx] if idx < len(res) else {}
                if not isinstance(row, dict) or row.get("ok") is False:
                    return False
                if str(row.get("status") or "") not in ("", "200"):
                    return False
                txt = row.get("text") or ""
                if not txt:
                    return False
                try:
                    jj = json.loads(txt)
                except Exception:
                    return False
                if not isinstance(jj, dict):
                    return False
                kind = idx % PER
                if kind == 0:    # GetRoleInfo
                    return bool(jj.get("role_info"))
                if kind == 1:    # GetBattleReport
                    return bool(jj.get("season")) or ((jj.get("result") or {}).get("error_code") == 0)
                return ((jj.get("result") or {}).get("error_code") == 0) or ("battles" in jj)

            # 逐请求校验（含 GetRoleInfo / GetBattleReport / GetRecentBattles），任意子请求偶发失败均单独补重（最多 2 轮）
            for retry_pass in range(2):
                if stop_flag and stop_flag():
                    break
                bad_idx = [i for i in range(len(items)) if not _item_ok(i)]
                if not bad_idx:
                    break
                time.sleep(0.35 + 0.35 * retry_pass)
                retry_items = [items[i] for i in bad_idx]
                try:
                    r2 = self.batch(retry_items, timeout=30, stop_flag=stop_flag)
                except Exception:
                    r2 = None
                if r2 and r2.get("results"):
                    rr2 = r2["results"]
                    for ri, orig_i in enumerate(bad_idx):
                        if ri >= len(rr2):
                            continue
                        row2 = rr2[ri] or {}
                        if row2.get("ok") is False or not row2.get("text"):
                            continue
                        if str(row2.get("status") or "") not in ("", "200"):
                            continue
                        res[orig_i] = row2

            def jget(i):
                try:
                    return json.loads(res[i].get("text") or "{}")
                except Exception:
                    return {}

            done_ts = time.time()
            for mk, s in enumerate(miss_subjects):
                j0 = jget(PER * mk)
                j1 = jget(PER * mk + 1)
                j2 = jget(PER * mk + 2)
                raw_by_subj[s] = (j0, j1, j2)
                # 仅当该玩家全部 3 个接口均成功且拿到了昵称时才写入短期缓存
                if (_item_ok(PER * mk) and _item_ok(PER * mk + 1) and _item_ok(PER * mk + 2)
                        and (j0.get("role_info") or {}).get("name")):
                    self._player_cache[(sid, s)] = (done_ts, j0, j1, j2)

        players = []
        raw_battles = []
        uuid2name = dict(AGENT_NAMES)
        # 分队优先级：官方抓包 live_team_of > 日志时间分批 team_of > 位置兜底
        team_map = {}
        for kk, vv in (linfo.get("team_of") or {}).items():
            team_map[str(kk).lower()] = vv
        for kk, vv in live_team_of.items():
            team_map[kk] = vv
        named = 0
        for k, s in enumerate(subjects):
            j0, j1, j2 = raw_by_subj.get(s, ({}, {}, {}))
            role = (j0.get("role_info") or {})
            rep = (j1.get("season") or {})
            recent = j2
            if role.get("name"):
                named += 1
            st = rep.get("stats") or {}
            ov = rep.get("overview") or {}
            char_stats = rep.get("characterStats") or []
            for c in char_stats:
                cid = (c.get("characterId") or "").lower()
                cnm = c.get("name") or ""
                if cid and cnm:
                    uuid2name[cid] = cnm
            agents = []
            for c in char_stats[:5]:
                agents.append({"name": c.get("name") or "", "games": c.get("gamenum") or "0",
                               "win_rate": c.get("win_rate") or 0, "kda": c.get("kda") or 0,
                               "acs": c.get("scoreAvg") or 0})
            raw = recent.get("battles") or []
            raw_battles.append(raw)
            battles = []
            for b in raw[:10]:
                battles.append({
                    "time": b.get("dtEventTime", ""), "map": map_label(b.get("mapId") or ""),
                    "k": b.get("statsKills"), "d": b.get("statsDeaths"), "a": b.get("statsAssists"),
                    "score": b.get("statsScore"), "rounds": b.get("roundsPlayed"),
                    "won": b.get("wonMatch"), "tier": b.get("competitiveTier"),
                    "queue": b.get("queueId"), "agent": b.get("characterId", ""), "agent_name": "",
                })
            team = team_map.get(s)
            if team is None:
                team = 0 if k < 5 else 1
            kills = int(st.get("statsKills") or 0)
            deaths = int(st.get("statsDeaths") or 0)
            assists = int(st.get("statsAssists") or 0)
            kda_val = float(st.get("statsKda") or 0)
            kd_val = (kills / deaths) if deaths > 0 else (float(kills) if kills > 0 else kda_val)
            winnum = st.get("winnum")
            players.append({
                "subject": s, "self": s == my_subject,
                "name": role.get("name") or "未知玩家#?",
                "level": role.get("level"),
                "tier": ov.get("itier_rank") or 0, "tier_label": rank_label(ov.get("itier_rank") or 0),
                "max_tier": ov.get("max_itier_rank") or 0,
                "max_tier_label": rank_label(ov.get("max_itier_rank") or 0),
                "games": st.get("gamenum") or 0, "winnum": winnum,
                "winrate": st.get("winrate") or 0,
                "kd": kd_val, "kda": kda_val,
                "acs": st.get("scoreAvg") or 0,
                "hs": ov.get("head_shot_rate") or 0,
                "adr": st.get("damageAvg") or 0,
                "kills": kills, "deaths": deaths, "assists": assists,
                "agents": agents, "recent": battles, "team": team,
            })
        if players and named == 0:
            raise RuntimeError("WeGame 接口没有返回玩家资料（登录可能已失效或请求过于频繁），请刷新 WeGame 页面后再试")
        # 近期对局里顺便补上英雄名（后续「本局英雄」和详情里都能用）
        for p in players:
            for b in p.get("recent") or []:
                cid = (b.get("agent") or "").lower()
                if cid:
                    b["agent_name"] = uuid2name.get(cid, "")

        # ---- 本局英雄 ----
        # 1) 首选游戏客户端自己的选人/对局抓包（match_live.json）；
        # 2) 其次 WeGame 近期战绩：优先用日志中的本局 matchId 精确匹配；
        #    仅当日志无 matchId 或战绩不含 matchId 字段时，才退回 dtEventTime 同场聚类；
        # 3) 查不到（对局还没结算完/已被新场次挤出近期 2 场）就退回日志里能确定的线索；
        # 4) 都没有就留空，不拿「常用特工」冒充。
        any_has_mid = any(bool(_norm_id(b.get("matchId") or "")) for bs in raw_battles for b in bs)
        use_exact_mid = bool(log_match_id and any_has_mid)
        cur_key = None if use_exact_mid else self._pick_match_key(raw_battles, pregame_local, end_local)
        cands = []
        for k, p in enumerate(players):
            m = None
            for b in raw_battles[k]:
                if use_exact_mid:
                    if _norm_id(b.get("matchId") or "") != log_match_id:
                        continue
                else:
                    if cur_key is None or self._battle_key(b, pregame_local, end_local) != cur_key:
                        continue
                cid = (b.get("characterId") or "").lower()
                an2 = uuid2name.get(cid, "")
                if an2:
                    m = {"agent": an2, "k": b.get("statsKills"), "d": b.get("statsDeaths"),
                         "a": b.get("statsAssists"), "won": 1 if b.get("wonMatch") else 0,
                         "rounds": b.get("roundsPlayed"), "rounds_won": b.get("roundsWon"),
                         "map": map_label(b.get("mapId") or ""),
                         "time": b.get("dtEventTime") or ""}
                break
            an_live = (live_raw.get(p["subject"]) or {}).get("agent") or ""
            hint = hints.get(p["subject"]) or ""
            if not hint:
                base_name = (p.get("name") or "").split("#")[0].strip().lower()
                hint = spawn_map.get(base_name, "")
            self_log = ""
            if p.get("self") and linfo.get("self_subject") and linfo.get("self_subject") == p["subject"]:
                self_log = linfo.get("self_agent") or ""
            cands.append({"m": m, "live": an_live, "log": hint, "self": self_log})

        # 同一支队伍里英雄不可能重复。按可靠程度依次占用：自己锁定 > 游戏抓包 > WeGame 同场战绩 > 日志线索；
        # 后来者若和队友撞了同一个英雄，宁可不显示也不显示错的。
        used = {}

        def _take(i, agent, src, meta=None):
            p = players[i]
            a = (agent or "").strip()
            if not a:
                return False
            u = used.setdefault(p["team"], set())
            if a in u:
                return False
            u.add(a)
            p["agent_now"] = a
            p["agent_src"] = src
            if meta:
                p["match"] = meta
            return True

        for i, p in enumerate(players):
            if p.get("self"):
                _take(i, cands[i]["self"], "log")
        for i, p in enumerate(players):
            if not p.get("agent_now"):
                _take(i, cands[i]["live"], "live")
        for i, p in enumerate(players):
            if not p.get("agent_now"):
                _take(i, (cands[i]["m"] or {}).get("agent", ""), "match", cands[i]["m"])
        for i, p in enumerate(players):
            if not p.get("agent_now"):
                _take(i, cands[i]["log"], "log")
        for p in players:
            p["agent_now"] = p.get("agent_now") or ""
            p["agent_src"] = p.get("agent_src") or ""

        # 车队/组队识别 + 高价值重点标签（疑似小号/炸鱼、大哥、连胜/连败）
        self._assign_squads(players, raw_battles, linfo=linfo)
        for p in players:
            p["tags"] = self._compute_player_tags(p)

        # 蓝方在前、红方在后，队内自己排第一、其余按 ACS 降序
        players.sort(key=lambda p: (p["team"], 0 if p["self"] else 1, -(p["acs"] or 0)))
        return {"sid": sid, "season_name": season_name, "self_subject": my_subject,
                "match_id": linfo.get("match_id") or "", "map_name": linfo.get("map_name") or "",
                "live_active": bool(live_raw), "cache_hits": cache_hits,
                "fetched_at": time.time(), "players": players}

    # ---- stop ----
    def stop(self):
        self._player_cache.clear()
        self._me_cache = None
        if self.proc is not None:
            try:
                if os.name == "nt":
                    # PyInstaller 单文件会再派生一个子进程，只 terminate 外层会留下占用端口的孤儿进程
                    subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                                   capture_output=True, creationflags=NO_WINDOW)
                    try:
                        self.proc.wait(timeout=5)
                    except Exception:
                        pass
                else:
                    self.proc.terminate()
                    self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        try:
            self.restore_proxy()
        finally:
            self.remove_ca()
        self.state = "idle"


# --------------------------------------------------------------------------- selftest
def selftest():
    b = Bridge(log=lambda m: print("[bridge]", m, flush=True))
    b.cleanup_leftover()
    log_path = detect_log_path()
    print("log:", log_path, flush=True)
    try:
        b.start_mitm()
        b.install_ca()
        since = time.time() - 2
        b.set_proxy_on()
        print(">>> 等待 WeGame 页面刷新（请点 WeGame 无畏契约页左上角刷新按钮）...", flush=True)
        ok = b.wait_agent(since, timeout=150)
        print("agent ready:", ok, flush=True)
        if not ok:
            return 2
        linfo = log_match_info(log_path)
        subs = linfo["subjects"]
        print("subjects:", len(subs), flush=True)
        data = b.query_all(subs, progress=lambda m: print("  .", m, flush=True), log_info=linfo)
        RESULT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print("\n== 同局全员战绩 ==", flush=True)
        print("%-28s %4s %8s %5s %6s %5s %6s %6s %6s" % ("玩家", "等级", "段位", "场次", "胜率", "KD", "ACS", "爆头率", "回合均伤"))
        for p in data["players"]:
            print("%-28s %4s %8s %5s %6.1f %5.2f %6.1f %5.1f%% %6.1f" % (
                p["name"] + ("(自己)" if p["self"] else ""), p["level"], p["tier_label"], p["games"],
                (p["winrate"] or 0) * 100, p["kd"], p["acs"], (p["hs"] or 0) * 100, p["adr"]), flush=True)
        return 0
    finally:
        b.stop()
        print("stopped & restored", flush=True)


# --------------------------------------------------------------------------- 界面 (本地 HTTP + Edge app 模式窗口)
HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="light">
<title>同局全员战绩</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNTYgMjU2Ij48ZGVmcz48bGluZWFyR3JhZGllbnQgaWQ9ImEiIHgxPSIwIiB5MT0iMCIgeDI9IjAiIHkyPSIxIj48c3RvcCBvZmZzZXQ9IjAiIHN0b3AtY29sb3I9IiMyMjI5MzYiLz48c3RvcCBvZmZzZXQ9IjEiIHN0b3AtY29sb3I9IiMwYjBlMTQiLz48L2xpbmVhckdyYWRpZW50PjxsaW5lYXJHcmFkaWVudCBpZD0iYiIgeDE9IjQ2IiB5MT0iNjIiIHgyPSIxMjgiIHkyPSIxOTYiIGdyYWRpZW50VW5pdHM9InVzZXJTcGFjZU9uVXNlIj48c3RvcCBvZmZzZXQ9IjAiIHN0b3AtY29sb3I9IiM2OGE4ZmYiLz48c3RvcCBvZmZzZXQ9IjEiIHN0b3AtY29sb3I9IiMyNTYzZWIiLz48L2xpbmVhckdyYWRpZW50PjxsaW5lYXJHcmFkaWVudCBpZD0iYyIgeDE9IjEyOCIgeTE9IjEzOCIgeDI9IjIxMCIgeTI9IjYyIiBncmFkaWVudFVuaXRzPSJ1c2VyU3BhY2VPblVzZSI+PHN0b3Agb2Zmc2V0PSIwIiBzdG9wLWNvbG9yPSIjZTAzYzQ2Ii8+PHN0b3Agb2Zmc2V0PSIxIiBzdG9wLWNvbG9yPSIjZmY3ZTc0Ii8+PC9saW5lYXJHcmFkaWVudD48L2RlZnM+PHJlY3QgeD0iMiIgeT0iMiIgd2lkdGg9IjI1MiIgaGVpZ2h0PSIyNTIiIHJ4PSI1NSIgZmlsbD0idXJsKCNhKSIvPjxwb2x5Z29uIHBvaW50cz0iNDYsNjIgOTIsNjIgMTI4LDEzOCAxMjgsMTk2IDEwNiwxOTYiIGZpbGw9InVybCgjYikiLz48cG9seWdvbiBwb2ludHM9IjEyOCwxMzggMTY0LDYyIDIxMCw2MiAxNTAsMTk2IDEyOCwxOTYiIGZpbGw9InVybCgjYykiLz48cmVjdCB4PSI0IiB5PSI0IiB3aWR0aD0iMjQ4IiBoZWlnaHQ9IjI0OCIgcng9IjUzIiBmaWxsPSJub25lIiBzdHJva2U9IiNmZmYiIHN0cm9rZS1vcGFjaXR5PSIuMTQiIHN0cm9rZS13aWR0aD0iMiIvPjwvc3ZnPg==">
<style>
:root{
  --bg:#f1f2f5; --paper:#ffffff; --paper2:#f6f7f9;
  --ink:#131822; --ink2:#4c5666; --ink3:#8791a1;
  --line:#e6e9ee; --line2:#d9dde4;
  --brand:#ff4655; --brand-d:#ee3a4a;
  --blue:#2563eb; --blue-d:#1d4ed8; --blue-soft:rgba(37,99,235,.062); --blue-line:rgba(37,99,235,.30); --blue-ring:rgba(37,99,235,.46);
  --red:#e5484d; --red-d:#c92a2f; --red-soft:rgba(229,72,77,.058); --red-line:rgba(229,72,77,.30); --red-ring:rgba(229,72,77,.44);
  --green:#16a34a; --green-d:#15803d; --amber:#d97706;
  --sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI Variable Text","Segoe UI","PingFang SC","Microsoft YaHei UI","Microsoft YaHei",sans-serif;
  --num:"Bahnschrift","DIN Alternate","Segoe UI Variable Display","Segoe UI",sans-serif;
  --mono:ui-monospace,"SF Mono","Cascadia Mono","Segoe UI Mono",Consolas,monospace;
  --shadow:0 1px 2px rgba(16,24,40,.04),0 12px 30px -20px rgba(16,24,40,.28);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;min-height:100vh;color:var(--ink);font:13px/1.5 var(--sans);-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;
  background:
    radial-gradient(760px 380px at 0% -6%, rgba(37,99,235,.085), transparent 62%),
    radial-gradient(760px 380px at 100% 2%, rgba(229,72,77,.075), transparent 62%),
    var(--bg);
  background-attachment:fixed;}
body::before{content:"";position:fixed;inset:0;z-index:0;pointer-events:none;
  background-image:radial-gradient(rgba(15,23,42,.05) 1px, transparent 1.3px);background-size:22px 22px;
  -webkit-mask-image:linear-gradient(180deg,#000 0%,rgba(0,0,0,.35) 45%,transparent 80%);mask-image:linear-gradient(180deg,#000 0%,rgba(0,0,0,.35) 45%,transparent 80%)}
body>*{position:relative;z-index:1}
::selection{background:rgba(37,99,235,.16)}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:rgba(15,23,42,.18);border-radius:8px;border:3px solid transparent;background-clip:content-box}
::-webkit-scrollbar-thumb:hover{background:rgba(15,23,42,.30);border:3px solid transparent;background-clip:content-box}
::-webkit-scrollbar-track,::-webkit-scrollbar-corner{background:transparent}
.hidden{display:none !important}

/* ---------- header ---------- */
header{position:sticky;top:0;z-index:30;display:flex;align-items:center;gap:10px;height:52px;padding:0 10px 0 16px;
  background:linear-gradient(180deg,rgba(255,255,255,.86),rgba(255,255,255,.74));backdrop-filter:blur(22px) saturate(180%);-webkit-backdrop-filter:blur(22px) saturate(180%);
  border-bottom:1px solid rgba(15,23,42,.075);-webkit-user-select:none;user-select:none;
  transition:background .2s ease,box-shadow .2s ease}
header.scrolled{background:linear-gradient(180deg,rgba(255,255,255,.94),rgba(255,255,255,.86));box-shadow:0 12px 26px -22px rgba(16,24,40,.5)}
.brand{display:flex;align-items:center;gap:9px;min-width:0;flex:none}
.logo{width:27px;height:27px;display:block;flex:none;border-radius:8px;
  box-shadow:0 4px 10px -3px rgba(15,23,42,.38),0 1px 2px rgba(15,23,42,.2)}
.wordmark{font-size:16.5px;font-weight:700;letter-spacing:.005em;line-height:1;color:#111826;white-space:nowrap}
.actions{margin-left:auto;display:flex;align-items:center;gap:7px;flex-wrap:nowrap}
.wctl{display:flex;align-items:center;gap:1px;margin-left:2px;padding-left:8px;border-left:1px solid rgba(15,23,42,.09);flex:none}
.wbtn{width:30px;height:30px;padding:0;border:none;border-radius:8px;background:transparent;box-shadow:none;color:#6f7a8a;
  display:inline-flex;align-items:center;justify-content:center;transition:background .14s ease,color .14s ease}
.wbtn svg{width:15px;height:15px;display:block}
.wbtn:hover:not(:disabled){background:rgba(15,23,42,.065);border-color:transparent;color:#131822}
.wbtn.close:hover:not(:disabled){background:#fde7e6;color:#d92534}
.wbtn:active:not(:disabled){transform:none}

button{appearance:none;-webkit-appearance:none;display:inline-flex;align-items:center;justify-content:center;gap:6px;
  background:#fff;color:#232b38;border:1px solid var(--line2);border-radius:10px;padding:7px 13px;
  font:600 12.5px/1.3 var(--sans);letter-spacing:.01em;cursor:pointer;white-space:nowrap;
  box-shadow:0 1px 2px rgba(16,24,40,.05);
  transition:background .15s ease,border-color .15s ease,color .15s ease,box-shadow .15s ease,transform .09s ease,opacity .15s ease}
button:hover:not(:disabled){background:#f6f7fa;border-color:#c4cbd6}
button:active:not(:disabled){transform:scale(.97)}
button:disabled{opacity:.45;cursor:default;box-shadow:none}
button:focus-visible{outline:2px solid rgba(37,99,235,.55);outline-offset:2px}
button.primary{background:linear-gradient(180deg,#ff5a67 0%,#ee3a4a 100%);border-color:#d92e3e;color:#fff;
  box-shadow:0 8px 16px -8px rgba(238,58,74,.7),inset 0 1px 0 rgba(255,255,255,.28)}
button.primary:hover:not(:disabled){background:linear-gradient(180deg,#ff6572 0%,#f24353 100%);border-color:#d92e3e}
button.ghost{background:transparent;border-color:transparent;box-shadow:none;color:var(--ink2)}
button.ghost:hover:not(:disabled){background:rgba(15,23,42,.055);border-color:transparent;color:var(--ink)}

.pill{display:inline-flex;align-items:center;gap:6px;padding:5px 11px;border-radius:999px;font-size:11.5px;font-weight:600;letter-spacing:.01em;
  background:#f3f4f6;color:#6b7280;border:1px solid #e5e7eb;white-space:nowrap;max-width:200px;overflow:hidden;text-overflow:ellipsis;flex:none}
.pill::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;flex:none}
.pill.ok{color:#15803d;background:#ecfdf3;border-color:#bbebcd}
.pill.warn{color:#b45309;background:#fff7e6;border-color:#f5dca6}
.pill.warn::before{animation:blink 1.6s ease-in-out infinite}
.pill.err{color:#b91c1c;background:#fef2f2;border-color:#f6c9c9}
@keyframes blink{0%,100%{opacity:1}50%{opacity:.3}}

/* ---------- banner / gamebar ---------- */
#banner{margin:12px 22px 0;padding:9px 13px;border-radius:12px;font-size:12.5px;line-height:1.5;color:#875600;background:#fff8e8;border:1px solid #f3ddb0;
  display:flex;align-items:center;gap:9px;box-shadow:0 1px 2px rgba(16,24,40,.03)}
#banner::before{content:"";width:7px;height:7px;border-radius:50%;background:#e2a32c;flex:none;box-shadow:0 0 0 3px rgba(226,163,44,.18)}
#banner b{color:#6a4400;font-weight:700}
#banner.err{color:#991b1b;background:#fef2f2;border-color:#f6c9c9}
#banner.err::before{background:#dc2626;box-shadow:0 0 0 3px rgba(220,38,38,.16)}
#banner.err b{color:#7f1d1d}
.gamebar{display:flex;align-items:center;gap:10px;margin:12px 22px 0;padding:6px 7px 6px 13px;background:var(--paper);border:1px solid var(--line);border-radius:13px;box-shadow:0 1px 2px rgba(16,24,40,.04)}
.gb-tag{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:700;color:var(--ink);white-space:nowrap}
.gb-tag::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--brand);box-shadow:0 0 0 3px rgba(255,70,85,.16)}
.gb-sep{width:1px;height:14px;background:var(--line2);flex:none}
#meta{flex:1;min-width:0;color:var(--ink3);font-size:11.5px;letter-spacing:.01em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}
#btnPick{padding:4px 10px;font-size:11.5px;border-radius:8px;color:var(--ink2);box-shadow:none}
#btnPick:hover:not(:disabled){color:var(--ink)}

/* ---------- layout ---------- */
main{display:block;padding:14px 22px 24px}

/* ---------- cards ---------- */
.card{background:var(--paper);border:1px solid var(--line);border-radius:16px;box-shadow:inset 0 1px 0 rgba(255,255,255,.75),var(--shadow);position:relative}
.side-blue{--team:var(--blue);--team-ink:var(--blue-d);--team-soft:var(--blue-soft);--team-line:var(--blue-line);--ring:var(--blue-ring)}
.side-red{--team:var(--red);--team-ink:var(--red-d);--team-soft:var(--red-soft);--team-line:var(--red-line);--ring:var(--red-ring)}

/* ---------- team card ---------- */
.team{margin-bottom:14px;overflow:hidden}
.team::before{content:"";position:absolute;left:0;right:0;top:0;height:84px;pointer-events:none;
  background:linear-gradient(180deg,var(--team-soft),rgba(255,255,255,0) 100%)}
.team-head{position:relative;display:flex;align-items:center;gap:10px;padding:12px 16px 8px}
.tbar{width:4px;height:17px;border-radius:3px;background:var(--team);flex:none}
.tname{font-size:15px;font-weight:700;letter-spacing:.01em;color:var(--ink);line-height:1}
.tsub{font-size:10.5px;font-weight:700;letter-spacing:.05em;padding:2px 7px;border-radius:999px;background:rgba(255,255,255,.7);color:var(--team-ink);border:1px solid var(--team-line);line-height:1.35}
.tavg{margin-left:auto;display:flex;align-items:center;gap:14px;font-size:11.5px;color:var(--ink3);white-space:nowrap}
.tavg .pair{display:inline-flex;align-items:baseline}
.tavg b{font-family:var(--num);font-weight:700;font-size:14.5px;color:var(--ink);margin-left:4px;letter-spacing:.02em}
.tavg i{width:3px;height:3px;border-radius:50%;background:#c3cad4}

.thead,.r-main{display:grid;grid-template-columns:minmax(0,1fr) 70px 44px 74px 62px 84px 64px 58px;column-gap:10px;align-items:center}
.thead{margin:0 14px;padding:0 0 7px;font-size:11px;color:var(--ink3);letter-spacing:.03em;border-bottom:1px solid var(--line);position:relative}
.thead span{text-align:center}
.thead span:first-child{text-align:left;padding-left:34px}
.tbody{position:relative;padding:2px 6px 6px}
.r-empty{padding:24px 8px 26px;text-align:center;color:var(--ink3);font-size:12px;letter-spacing:.02em}

.row{position:relative;padding:8px 8px 7px;border-radius:11px;cursor:pointer;outline:none;
  transition:background .15s ease,box-shadow .16s ease}
.row:hover{background:#f7f8fa}
.row:focus-visible{box-shadow:inset 0 0 0 2px var(--ring)}
.row.sel{background:linear-gradient(90deg,var(--team-soft),rgba(255,255,255,0) 88%);box-shadow:inset 0 0 0 1.5px var(--ring)}
.row.self{background:linear-gradient(90deg,rgba(255,70,85,.085),rgba(255,70,85,0) 82%)}
.row.self:hover{background:linear-gradient(90deg,rgba(255,70,85,.125),rgba(255,70,85,.015) 82%)}
.row.self.sel{box-shadow:inset 0 0 0 1.5px rgba(255,70,85,.5)}
.row + .row::before{content:"";position:absolute;left:10px;right:10px;top:0;height:1px;background:#eef0f3;pointer-events:none}
.row.sel::before,.row.sel + .row::before{opacity:0}

.who{display:flex;align-items:center;gap:6px;min-width:0}
.ava{width:26px;height:26px;border-radius:50%;flex:none;margin-right:2px;display:grid;place-items:center;font:700 11.5px var(--sans);
  background:linear-gradient(135deg,#e6efff,#c9dcff);color:#1d4ed8;border:1px solid rgba(37,99,235,.22)}
.side-red .ava{background:linear-gradient(135deg,#ffe9e7,#ffd1ce);color:#c22a2f;border-color:rgba(229,72,77,.22)}
.ava.self{background:linear-gradient(160deg,#ff5b69,#e93646);color:#fff;border-color:rgba(190,30,45,.5);box-shadow:0 3px 8px -3px rgba(234,52,69,.6)}
.pname{font-size:13px;font-weight:600;color:#1a212e;letter-spacing:.005em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.row.self .pname{font-weight:700}
.tagself{flex:none;font-size:10px;font-weight:700;letter-spacing:.05em;padding:1.5px 6px;border-radius:6px;background:rgba(255,70,85,.1);color:#e03543;border:1px solid rgba(255,70,85,.26);line-height:1.4}
.mtag{flex:none;font-size:10px;font-weight:700;letter-spacing:.03em;padding:1.5px 5.5px;border-radius:6px;line-height:1.35;white-space:nowrap}
.mtag.sq-1{background:#eef2ff;color:#4338ca;border:1px solid rgba(67,56,202,.22)}
.mtag.sq-2{background:#ecfeff;color:#0e7490;border:1px solid rgba(14,116,144,.22)}
.mtag.sq-3{background:#f5f3ff;color:#6d28d9;border:1px solid rgba(109,40,217,.22)}
.mtag.smurf{background:#fff1f2;color:#be123c;border:1px solid rgba(190,18,60,.26)}
.mtag.carry{background:#fffbeb;color:#b45309;border:1px solid rgba(180,83,9,.26)}
.mtag.hot{background:#ecfdf5;color:#15803d;border:1px solid rgba(21,128,61,.24)}
.mtag.cold{background:#f3f4f6;color:#64748b;border:1px solid rgba(100,116,139,.22)}

.rank{display:inline-flex;align-items:center;justify-content:center;padding:2.5px 8px;border-radius:7px;font-size:11.5px;font-weight:600;letter-spacing:.01em;white-space:nowrap;
  background:#f1f3f5;color:#5b6472;border:1px solid rgba(15,23,42,.06)}
.rk-bronze{background:#fbf0e5;color:#96582b;border-color:rgba(150,88,43,.12)}
.rk-silver{background:#eef1f5;color:#526174;border-color:rgba(82,97,116,.12)}
.rk-gold{background:#fbf2d7;color:#8f6a0c;border-color:rgba(143,106,12,.14)}
.rk-plat{background:#e0f3f1;color:#0e746c;border-color:rgba(14,116,108,.14)}
.rk-dia{background:#e9e7fb;color:#5642c6;border-color:rgba(86,66,198,.14)}
.rk-asc{background:#dcf0e2;color:#1c7a3c;border-color:rgba(28,122,60,.14)}
.rk-imm{background:#fde3e3;color:#b42323;border-color:rgba(180,35,35,.14)}
.rk-rad{background:#fbe3ee;color:#ad1c4c;border-color:rgba(173,28,76,.15)}
.rk-iron{background:#eef0f2;color:#4a5562}

.r-lv{font:600 13px var(--num);text-align:center;color:#2c3543;letter-spacing:.03em}
.r-lv.low{color:#e5484d;font-weight:700}
.r-kd{display:flex;flex-direction:column;align-items:center;gap:3px}
.r-kd .v{font:700 15px/1 var(--num);letter-spacing:.02em;color:#2c3543}
.r-kd .bar{display:block;width:42px;height:3px;border-radius:99px;background:#ebeef2;overflow:hidden}
.r-kd .bar b{display:block;height:100%;border-radius:99px;background:#a3adbb;transition:width .3s cubic-bezier(.2,.8,.2,1)}
.r-kd.hot .v{color:#e5484d}
.r-kd.hot .bar b{background:linear-gradient(90deg,#ff8a5c,#e5484d)}
.r-kd.warm .v{color:#d97706}
.r-kd.warm .bar b{background:linear-gradient(90deg,#f6c05a,#e08a0c)}
.r-acs{font:600 15px/1 var(--num);text-align:center;color:#2c3543;letter-spacing:.02em}
.r-wr{display:flex;flex-direction:column;align-items:center;gap:2px;line-height:1}
.r-wr .v{font:700 14.5px/1.05 var(--num);letter-spacing:.02em;color:#2c3543}
.r-wr .v.g{color:#15803d}.r-wr .v.r{color:#dc2626}
.r-wr .s{font-size:10.5px;color:var(--ink3);letter-spacing:.01em;white-space:nowrap}
.r-form{display:flex;align-items:center;justify-content:center;gap:3px;min-height:16px}
.dot{width:8px;height:16px;border-radius:3px;display:block;background:#e5e7eb}
.dot.w{background:linear-gradient(180deg,#34d399,#16a34a)}
.dot.l{background:linear-gradient(180deg,#fb8f8f,#e5484d)}
.formnone{color:#b6bdc8;font-size:11px}
.r-cp{display:flex;align-items:center;justify-content:flex-end;gap:2px}
.copybtn{width:28px;height:28px;border-radius:8px;padding:0;background:transparent;border:1px solid transparent;box-shadow:none;color:#9aa5b4;
  display:inline-flex;align-items:center;justify-content:center;transition:background .15s,color .15s,border-color .15s,transform .08s}
.copybtn svg{width:15px;height:15px;display:block}
.copybtn:hover:not(:disabled){background:#eef1f5;color:#1f2937;border-color:#e2e6ec}
.copybtn:active:not(:disabled){transform:scale(.9)}
.copybtn.ok{color:#15803d;background:#e9f9ef;border-color:#b7ebc9}
.copybtn.fail{color:#dc2626;background:#fef2f2;border-color:#f6c9c9}

.r-sub{display:flex;flex-wrap:wrap;gap:3px 16px;padding:3px 2px 0 34px;font-size:11.3px;line-height:1.5;color:#8b94a3;letter-spacing:.005em}
.r-sub b{font:600 12px var(--num);color:#49546a;margin-left:3px;letter-spacing:.02em}
.r-sub .curhero{display:inline-flex;align-items:center;gap:5px;padding:1px 8px 1px 4px;border-radius:999px;margin-right:2px;
  background:var(--team-soft,rgba(15,23,42,.05));border:1px solid var(--team-line,rgba(15,23,42,.12));color:var(--team-ink,#3b4657);
  font-size:11px;line-height:16px;letter-spacing:.02em}
.r-sub .curhero i{width:14px;height:14px;border-radius:50%;display:grid;place-items:center;flex:none;font-style:normal;
  font:700 8.5px/1 var(--sans);color:#fff;background:var(--team,var(--ink3));letter-spacing:0}
.r-sub .curhero em{font-style:normal;color:var(--ink3);font-weight:500}
.r-sub .curhero b{font:700 12px/1 var(--sans);color:var(--team-ink,#1f2733);margin-left:0;letter-spacing:.02em}

/* ---------- VS badge ---------- */
.vs{width:34px;height:34px;margin:-24px auto -24px;border-radius:50%;background:#fff;border:1px solid var(--line2);display:grid;place-items:center;position:relative;z-index:3;
  box-shadow:0 0 0 4px #f1f2f5,0 8px 18px -8px rgba(16,24,40,.35)}
.vs b{font:700 11.5px var(--num);letter-spacing:.06em;transform:skewX(-8deg);background:linear-gradient(90deg,#2563eb,#e5484d);-webkit-background-clip:text;background-clip:text;color:transparent}

/* ---------- empty hero ---------- */
.emptyhero{margin-bottom:14px;padding:42px 24px 46px;display:flex;flex-direction:column;align-items:center;text-align:center}
.emptyhero .logo{width:48px;height:48px;border-radius:14px;box-shadow:0 10px 20px -8px rgba(15,23,42,.42)}
.emptyhero h3{margin:14px 0 0;font-size:16px;font-weight:700;letter-spacing:-.005em;color:var(--ink)}
.emptyhero p{margin:6px 0 0;font-size:12.5px;color:var(--ink3);max-width:430px;line-height:1.65}
.emptyhero p b{color:var(--ink2);font-weight:600}

/* ---------- detail ---------- */
.detail{padding:15px 18px 17px;margin-bottom:0;overflow:hidden;scroll-margin-top:64px}
.detail::before{content:"";position:absolute;left:0;right:0;top:0;height:96px;pointer-events:none;
  background:linear-gradient(180deg,var(--team-soft,transparent),rgba(255,255,255,0) 100%)}
.detail.empty{padding:30px 18px;text-align:center;color:var(--ink3);font-size:12.5px;letter-spacing:.01em}
.d-inner{position:relative}
.d-head{display:flex;align-items:flex-end;justify-content:space-between;gap:12px 16px;flex-wrap:wrap}
.d-eyebrow{display:flex;align-items:center;gap:6px;font-size:11px;font-weight:700;letter-spacing:.09em;color:var(--ink3);margin-bottom:5px}
.d-eyebrow i{width:6px;height:6px;border-radius:50%;background:var(--team);display:block}
.d-name{font-size:21px;font-weight:700;letter-spacing:-.01em;line-height:1.22;color:#0f141d;word-break:break-all}
.d-name .tagself,.d-name .mtag{vertical-align:3px;margin-left:6px;font-size:10.5px;padding:2px 7px}
.d-facts{display:flex;gap:7px;flex-wrap:wrap}
.fact{display:inline-flex;align-items:baseline;gap:5px;background:rgba(255,255,255,.78);border:1px solid #e9ecf1;border-radius:9px;padding:5px 11px}
.fact i{font-style:normal;font-size:11px;color:var(--ink3)}
.fact b{font-size:12.5px;font-weight:600;color:#1f2733}
.fact b.num{font-family:var(--num);font-size:14px;letter-spacing:.03em}

.nowbar{display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap;margin-top:11px;padding:7px 12px;border-radius:12px;
  background:linear-gradient(90deg,var(--team-soft),rgba(255,255,255,0) 78%);border:1px solid var(--team-line)}
.nowhero{display:inline-flex;align-items:center;gap:6px;min-width:0}
.nowhero i{width:20px;height:20px;border-radius:50%;display:grid;place-items:center;flex:none;font-style:normal;
  font:700 10.5px/1 var(--sans);color:#fff;background:var(--team);box-shadow:0 2px 5px -2px var(--team-line)}
.nowhero em{font-style:normal;font-size:11px;color:var(--ink3);letter-spacing:.04em}
.nowhero b{font-size:14px;font-weight:700;color:var(--team-ink);letter-spacing:.01em}
.nowitem{display:inline-flex;align-items:baseline;gap:5px;font-size:11px;color:var(--ink3);white-space:nowrap}
.nowitem em{font-style:normal;letter-spacing:.03em}
.nowitem b{font:700 14px/1 var(--num);color:#1f2733;letter-spacing:.02em}
.nowitem b i{font-style:normal}
.nowitem b i.k{color:#2563eb}.nowitem b i.d{color:#e5484d}.nowitem b i.a{color:#d97706}
.nowtag{display:inline-flex;align-items:center;justify-content:center;font-size:10.5px;font-weight:700;padding:1.5px 7px;border-radius:6px;line-height:1.35}
.nowtag.w{background:#e9f9ef;color:#15803d;border:1px solid #c4eed4}
.nowtag.l{background:#fef1f0;color:#dc2626;border:1px solid #f8d0ce}

.tiles{display:grid;grid-template-columns:repeat(6,1fr);gap:8px;margin-top:13px}
.tile{background:var(--paper2);border:1px solid #eef0f3;border-radius:12px;padding:9px 12px 10px;min-width:0;box-shadow:inset 0 1px 0 rgba(255,255,255,.8);animation:tileIn .32s cubic-bezier(.2,.8,.2,1) both}
.tile .k{font-size:11px;color:var(--ink3);letter-spacing:.02em;margin-bottom:3px;white-space:nowrap}
.tile .v{font:700 21px/1.1 var(--num);letter-spacing:.02em;color:#131a24;white-space:nowrap}
.tile .v.g{color:#15803d}.tile .v.r{color:#dc2626}.tile .v.hot{color:#e5484d}.tile .v.warm{color:#d97706}
@keyframes tileIn{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:none}}

.kda{display:flex;align-items:center;gap:14px;margin-top:8px;background:var(--paper2);border:1px solid #eef0f3;border-radius:12px;padding:9px 13px}
.kda .lab{font-size:11px;color:var(--ink3);white-space:nowrap;letter-spacing:.02em}
.kda .nums{display:flex;align-items:baseline;font-family:var(--num);font-weight:700;font-size:16px;letter-spacing:.03em;white-space:nowrap}
.kda .nums em{font-style:normal;color:#c3cad4;font-weight:400;margin:0 6px;font-size:12px}
.kda .nums .k{color:#2563eb}.kda .nums .d{color:#e5484d}.kda .nums .a{color:#d97706}
.kda .bar{flex:1;min-width:60px;height:6px;border-radius:99px;display:flex;gap:2px}
.kda .bar i{display:block;height:100%;border-radius:99px;min-width:4px}
.kda .bar i.k{background:#5b93f5}.kda .bar i.d{background:#f27a7d}.kda .bar i.a{background:#f0b24a}
.kda .kda-tag{font-size:11px;color:var(--ink3);white-space:nowrap;padding-left:8px;border-left:1px solid var(--line)}
.kda .kda-tag b{font:700 13.5px var(--num);color:#1f2733;margin-left:4px;letter-spacing:.02em}

.agsec,.recentsec{margin-top:13px;position:relative}
.d-label{display:flex;align-items:center;gap:6px;font-size:11.5px;font-weight:700;letter-spacing:.08em;color:#3b4657;margin-bottom:7px}
.d-label::before{content:"";width:3px;height:11px;border-radius:2px;background:var(--team,var(--ink3))}
.d-label .cnt{font-weight:500;color:var(--ink3);letter-spacing:.02em;margin-left:2px}
.agents{display:grid;grid-template-columns:repeat(auto-fit,minmax(166px,1fr));gap:7px}
.ag{background:var(--paper2);border:1px solid #eef0f3;border-radius:11px;padding:8px 10px 9px;min-width:0;animation:tileIn .32s cubic-bezier(.2,.8,.2,1) both}
.agtop{display:flex;align-items:center;gap:8px;min-width:0}
.ag .ab{width:24px;height:24px;border-radius:7px;background:#fff;border:1px solid #e3e7ec;display:grid;place-items:center;font:700 11.5px var(--sans);color:#4b5563;flex:none}
.agtop b{font-size:12.5px;font-weight:700;color:#1b2330;white-space:nowrap}
.agm{margin-left:auto;font-size:10.8px;color:var(--ink3);white-space:nowrap}
.agstats{display:grid;grid-template-columns:repeat(3,1fr);margin-top:7px;padding-top:6px;border-top:1px dashed #e3e8ee;column-gap:4px}
.agstats span{display:flex;flex-direction:column;gap:1px;min-width:0}
.agstats i{font-style:normal;font-size:9.8px;color:#9aa5b4;letter-spacing:.03em;white-space:nowrap}
.agstats b{font:600 12.3px var(--num);color:#2c3543;letter-spacing:.02em;white-space:nowrap}
.agstats b.g{color:#15803d}

.mlist{display:grid;grid-template-columns:1fr 1fr;column-gap:24px;row-gap:0}
.mrow{display:grid;grid-template-columns:24px minmax(0,1fr) 96px 74px 62px;align-items:center;column-gap:8px;padding:6px 2px;border-bottom:1px solid #f0f2f5}
.mres{display:inline-flex;align-items:center;justify-content:center;width:22px;height:19px;border-radius:6px;font-size:10.5px;font-weight:700}
.mres.w{background:#e9f9ef;color:#15803d;border:1px solid #c4eed4}
.mres.l{background:#fef1f0;color:#dc2626;border:1px solid #f8d0ce}
.m-map{font-weight:600;color:#232b38;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12.3px}
.m-map em{font-style:normal;font-weight:500;color:var(--ink3);font-size:11px;margin-left:6px}
.m-time{color:var(--ink3);font:500 11.3px var(--num);letter-spacing:.04em;text-align:right;white-space:nowrap}
.m-kda{font:600 12.5px var(--num);color:#1b2330;text-align:right;letter-spacing:.03em;white-space:nowrap}
.m-acs{font:500 11px var(--num);color:var(--ink3);text-align:right;letter-spacing:.03em;white-space:nowrap}

/* ---------- toast ---------- */
#toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(8px) scale(.96);background:rgba(17,24,39,.94);backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);
  border:1px solid rgba(255,255,255,.14);color:#fff;padding:9px 16px;border-radius:999px;font-size:12.5px;font-weight:500;letter-spacing:.01em;
  opacity:0;pointer-events:none;transition:opacity .2s ease,transform .24s cubic-bezier(.2,.8,.2,1);z-index:99;box-shadow:0 14px 34px -10px rgba(15,23,42,.5)}
#toast.show{opacity:1;transform:translateX(-50%) translateY(0) scale(1)}

@media (prefers-reduced-transparency: reduce){
  header{background:#fff;backdrop-filter:none;-webkit-backdrop-filter:none}
  #toast{background:#111827;backdrop-filter:none;-webkit-backdrop-filter:none}
  body::before{display:none}
}
@media (prefers-reduced-motion: reduce){
  html{scroll-behavior:auto}
  *{transition:none !important;animation:none !important}
}
</style>
</head>
<body>
<header>
  <div class="brand">
    <svg class="logo" viewBox="0 0 256 256" aria-hidden="true"><defs><linearGradient id="lBg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#252d3b"/><stop offset="1" stop-color="#0b0e14"/></linearGradient><radialGradient id="lGl" cx=".24" cy=".2" r=".62"><stop offset="0" stop-color="#3b82f6" stop-opacity=".5"/><stop offset="1" stop-color="#3b82f6" stop-opacity="0"/></radialGradient><radialGradient id="lGr" cx=".76" cy=".2" r=".62"><stop offset="0" stop-color="#e5484d" stop-opacity=".46"/><stop offset="1" stop-color="#e5484d" stop-opacity="0"/></radialGradient><linearGradient id="lBl" x1="46" y1="62" x2="128" y2="196" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#68a8ff"/><stop offset="1" stop-color="#2563eb"/></linearGradient><linearGradient id="lRd" x1="128" y1="138" x2="210" y2="62" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#e03c46"/><stop offset="1" stop-color="#ff7e74"/></linearGradient></defs><rect x="2" y="2" width="252" height="252" rx="55" fill="url(#lBg)"/><rect x="2" y="2" width="252" height="252" rx="55" fill="url(#lGl)"/><rect x="2" y="2" width="252" height="252" rx="55" fill="url(#lGr)"/><polygon points="46,62 92,62 128,138 128,196 106,196" fill="url(#lBl)"/><polygon points="128,138 164,62 210,62 150,196 128,196" fill="url(#lRd)"/><rect x="4" y="4" width="248" height="248" rx="53" fill="none" stroke="#fff" stroke-opacity=".14" stroke-width="2"/></svg>
    <div class="wordmark">同局全员战绩</div>
  </div>
  <div class="actions">
    <div id="pill" class="pill">未连接</div>
    <button id="btnConnect" class="primary">连接数据源</button>
    <button id="btnRefresh">刷新数据</button>
    <button id="btnStop">断开并还原</button>
    <button id="btnQuit" class="ghost" title="退出程序并还原系统">退出</button>
  </div>
  <div class="wctl hidden" id="wctl">
    <button class="wbtn" id="btnMin" title="最小化" aria-label="最小化"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M6 12.5h12"/></svg></button>
    <button class="wbtn close" id="btnClose" title="关闭" aria-label="关闭"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M6.6 6.6l10.8 10.8M17.4 6.6L6.6 17.4"/></svg></button>
  </div>
</header>
<div id="banner" class="hidden"></div>
<div class="gamebar">
  <span class="gb-tag">当前对局</span>
  <span class="gb-sep"></span>
  <div class="meta" id="meta">加载中…</div>
  <button id="btnPick" title="找不到日志时，手动选择 ShooterGame.log 文件">选择日志…</button>
</div>
<main>
  <section class="card team side-blue hidden" id="teamBlue">
    <div class="team-head">
      <span class="tbar"></span><span class="tname">蓝方</span><span class="tsub">我方</span>
      <div class="tavg"><span class="pair">均 KD <b id="avgKdBlue">0.00</b></span><i></i><span class="pair">均 ACS <b id="avgAcsBlue">0</b></span></div>
    </div>
    <div class="thead"><span>玩家</span><span>段位</span><span>等级</span><span>场均 KD</span><span>场均 ACS</span><span>胜率</span><span>近期</span><span></span></div>
    <div class="tbody" id="tbBlue"></div>
  </section>
  <div class="vs hidden" id="vsBadge" aria-hidden="true"><b>VS</b></div>
  <section class="card team side-red hidden" id="teamRed">
    <div class="team-head">
      <span class="tbar"></span><span class="tname">红方</span><span class="tsub">对手</span>
      <div class="tavg"><span class="pair">均 KD <b id="avgKdRed">0.00</b></span><i></i><span class="pair">均 ACS <b id="avgAcsRed">0</b></span></div>
    </div>
    <div class="thead"><span>玩家</span><span>段位</span><span>等级</span><span>场均 KD</span><span>场均 ACS</span><span>胜率</span><span>近期</span><span></span></div>
    <div class="tbody" id="tbRed"></div>
  </section>
  <section class="card emptyhero" id="emptyAll">
    <svg class="logo" viewBox="0 0 256 256" aria-hidden="true"><defs><linearGradient id="eBg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#252d3b"/><stop offset="1" stop-color="#0b0e14"/></linearGradient><radialGradient id="eGl" cx=".24" cy=".2" r=".62"><stop offset="0" stop-color="#3b82f6" stop-opacity=".5"/><stop offset="1" stop-color="#3b82f6" stop-opacity="0"/></radialGradient><radialGradient id="eGr" cx=".76" cy=".2" r=".62"><stop offset="0" stop-color="#e5484d" stop-opacity=".46"/><stop offset="1" stop-color="#e5484d" stop-opacity="0"/></radialGradient><linearGradient id="eBl" x1="46" y1="62" x2="128" y2="196" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#68a8ff"/><stop offset="1" stop-color="#2563eb"/></linearGradient><linearGradient id="eRd" x1="128" y1="138" x2="210" y2="62" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#e03c46"/><stop offset="1" stop-color="#ff7e74"/></linearGradient></defs><rect x="2" y="2" width="252" height="252" rx="55" fill="url(#eBg)"/><rect x="2" y="2" width="252" height="252" rx="55" fill="url(#eGl)"/><rect x="2" y="2" width="252" height="252" rx="55" fill="url(#eGr)"/><polygon points="46,62 92,62 128,138 128,196 106,196" fill="url(#eBl)"/><polygon points="128,138 164,62 210,62 150,196 128,196" fill="url(#eRd)"/><rect x="4" y="4" width="248" height="248" rx="53" fill="none" stroke="#fff" stroke-opacity=".14" stroke-width="2"/></svg>
    <h3>还没有这一局的名单</h3>
    <p>点右上角 <b>「连接数据源」</b>，在 WeGame → 无畏契约 页面点一次 <b>↻</b>，几秒后 10 名玩家就会出现在这里。</p>
  </section>
  <section class="card detail empty" id="detail">点上方任意一名玩家，这里会显示他的本局英雄、生涯、常用特工与最近对局。</section>
</main>
<div id="toast"></div>
<script>
let curData=null, curFetched=0, selSubj=null, tableBound=false;
const $=id=>document.getElementById(id);
const ICOPY='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="8.6" y="8.6" width="11.4" height="11.4" rx="2.6"/><path d="M15.4 8.6V6A2.4 2.4 0 0 0 13 3.6H6.4A2.4 2.4 0 0 0 4 6v6.6A2.4 2.4 0 0 0 6.4 15h2.2"/></svg>';
const IBRIEF='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M13.2 3.2 5.6 13.4h5.1L10.2 20.8 18.4 10.3h-5.2l0-7.1z"/></svg>';
const ICHECK='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.6l4.5 4.5L19 7.4"/></svg>';
const IFAIL='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5.8v8"/><circle cx="12" cy="18.2" r="1.15" fill="currentColor" stroke="none"/></svg>';
const MAP_CN={ascent:'亚海悬城',bonsai:'霓虹町',canyon:'裂变峡谷',duality:'源工重镇',foxtrot:'微风岛屿',infinity:'幽邃地窟',jam:'莲华古城',juliett:'日落之城',pitt:'深海明珠',plummet:'天枢云阙',port:'森寒冬港',rook:'盐海矿镇',triad:'隐世修所',hurm_alley:'商街',hurm_bowl:'古城',hurm_helix:'渔市',hurm_hightide:'乱次元',hurm_yard:'小镇',abilitydraft:'异变轮战',skirmish_a:'斗牛 1',skirmish_b:'斗牛 2',skirmish_c:'斗牛 3',skirmish_d:'斗牛 4',skirmish_e:'斗牛 5',npev2:'基础训练',range:'靶场',rangev2:'靶场'};
function mapCn(m){ const s=String(m||'').trim().split('/').pop(); return s?(MAP_CN[s.toLowerCase()]||s):'?'; }
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function pct(x){return (Number(x||0)*100).toFixed(1)+'%';}
function f1(x){return Number(x||0).toFixed(1);}
function f2(x){return Number(x||0).toFixed(2);}
function short(t){return (t||'').slice(5,16);}
function fmtRec(b){ let acs=''; if(b.score&&b.rounds){acs=' ACS '+Math.round(Number(b.score)/Math.max(1,Number(b.rounds)));} return `${short(b.time)} ${mapCn(b.map)} ${b.k}/${b.d}/${b.a}${acs} ${b.won?'胜':'负'}`; }
function playerText(p){
  const L=[];
  const kdaPart=p.kda!=null?` ｜ KDA ${f2(p.kda)}`:'';
  const acsTxt=Number(p.acs||0)>0?f1(p.acs):'—';
  const adrTxt=Number(p.adr||0)>0?f1(p.adr):'—';
  L.push(`${p.name}${p.self?'（自己）':''}`);
  const bdg=[];
  if(p.squad_label) bdg.push(p.squad_label+(p.squad_mates&&p.squad_mates.length?'（同车: '+p.squad_mates.join('、')+'）':''));
  playerTags(p).forEach(t=>bdg.push(t.t));
  if(bdg.length) L.push('标签: '+bdg.join(' ｜ '));
  L.push(`等级: ${p.level==null?'—':p.level} ｜ 当前段位: ${p.tier_label} ｜ 生涯最高: ${p.max_tier_label||'—'}`);
  L.push(`本赛季: ${p.games} 场 ｜ 胜率 ${pct(p.winrate)} ｜ KD ${f2(p.kd)}${kdaPart} ｜ ACS ${acsTxt} ｜ 爆头率 ${pct(p.hs)} ｜ 回合均伤 ${adrTxt} ｜ 击杀/死亡/助攻 ${p.kills}/${p.deaths}/${p.assists}`);
  if(p.agent_now){
    let hn='本局英雄: '+p.agent_now;
    if(p.match&&p.match.k!=null){ hn+='（本局 '+p.match.k+'/'+p.match.d+'/'+p.match.a+' '+(p.match.won?'胜':'负')+(p.match.map?' · '+mapCn(p.match.map):'')+'）'; }
    L.push(hn);
  }
  if(p.agents&&p.agents.length) L.push('常用特工: '+p.agents.map(a=>`${a.name}(${a.games}场 胜率${pct(a.win_rate)} KDA ${f2(a.kda)} ACS ${f1(a.acs)})`).join(' ｜ '));
  if(p.recent&&p.recent.length){ L.push(`最近对局(${p.recent.length}场):`); p.recent.slice(0,10).forEach(b=>L.push('  '+fmtRec(b))); }
  return L.join('\n');
}
// 简版一行：昵称 本局英雄 段位 KD 1.09 P59 ACS 274 2场2胜 296 级
function playerBrief(p){
  const tier=String(p.tier_label||'—').replace(/1$/,'I').replace(/2$/,'II').replace(/3$/,'III');
  const wr=Number(p.winrate||0), g=Number(p.games||0)||0;
  const wins=(p.winnum!=null&&p.winnum!=='')?Number(p.winnum):Math.round(g*wr);
  return [p.name, p.agent_now||'', tier, 'KD '+f2(p.kd), 'P'+Math.round(wr*100), 'ACS '+Math.round(Number(p.acs||0)),
          g+'场'+wins+'胜', (p.level==null?'—':p.level)+' 级'].filter(x=>x!=='').join(' ');
}
function tierKey(t){
  t=String(t||'');
  if(!t||t.indexOf('未')===0) return 'unranked';
  const c=t[0];
  if(c==='黑') return 'iron'; if(c==='青') return 'bronze'; if(c==='白') return 'silver'; if(c==='黄') return 'gold';
  if(c==='铂') return 'plat'; if(c==='钻') return 'dia'; if(c==='超') return 'asc'; if(c==='神') return 'imm'; if(c==='源') return 'rad';
  return 'unranked';
}
function kdClass(k){ k=Number(k||0); return k>=1.4?'hot':(k>=1.05?'warm':''); }
function playerTags(p){
  if(Array.isArray(p.tags)) return p.tags;
  const out=[];
  const lv=p.level, g=Number(p.games||0), kd=Number(p.kd||0), acs=Number(p.acs||0), wr=Number(p.winrate||0);
  let smurf=false;
  if(lv!=null && lv>0 && lv<=40 && ((g>=3 && kd>=1.50) || (g>=3 && acs>=320 && kd>=1.25) || (g>=2 && kd>=1.80))){
    smurf=true;
    out.push({k:'smurf', t:'炸鱼', tip:`低等级（${lv} 级）高数据（KD ${f2(kd)}${acs>0?' / ACS '+Math.round(acs):''}），疑似小号`});
  }
  if(!smurf && g>=8 && ((kd>=1.40 && acs>=260) || (acs>=320 && kd>=1.25) || kd>=1.55)){
    out.push({k:'carry', t:'大哥', tip:`赛季核心输出（KD ${f2(kd)}${acs>0?' / ACS '+Math.round(acs):''}）`});
  }
  const rec=p.recent||[];
  if(rec.length>=2){
    let ws=0, ls=0;
    for(const b of rec){ if(b.won) ws++; else break; }
    if(!ws) for(const b of rec){ if(!b.won) ls++; else break; }
    if(ws>=3) out.push({k:'hot', t:ws+'连胜', tip:`近期 ${ws} 连胜，手感火热`});
    else if(ws===2 && rec.length===2 && (wr>=0.55 || kd>=1.20)) out.push({k:'hot', t:'连胜', tip:'近期 2 场全胜，状态出色'});
    else if(ls>=3) out.push({k:'cold', t:ls+'连败', tip:`近期 ${ls} 连败，状态低迷`});
    else if(ls===2 && rec.length===2 && (wr<0.48 || kd<0.90)) out.push({k:'cold', t:'连败', tip:'近期 2 场连败，状态偏低'});
  }
  return out.slice(0,2);
}
function badgesHtml(p){
  let h='';
  if(p.squad_label){
    const sqCls='sq-'+Math.min(3, Math.max(1, Number(p.squad_id||1)));
    const tip=p.squad_mates&&p.squad_mates.length?('同队'+p.squad_label+'：'+p.squad_mates.join('、')):('同队'+p.squad_label);
    h+=`<span class="mtag ${sqCls}" title="${esc(tip)}">${esc(p.squad_label)}</span>`;
  }
  playerTags(p).forEach(t=>{
    h+=`<span class="mtag ${esc(t.k)}" title="${esc(t.tip||t.t)}">${esc(t.t)}</span>`;
  });
  return h;
}
let toastTimer=0;
function toast(msg){ const t=$('toast'); t.textContent=msg; t.classList.add('show'); clearTimeout(toastTimer); toastTimer=setTimeout(()=>t.classList.remove('show'), 1600); }
async function copyPlayer(p, btn, kind){
  const brief=kind==='brief';
  const text=brief?playerBrief(p):playerText(p);
  let ok=false;
  try{ await navigator.clipboard.writeText(text); ok=true; }catch(e){}
  if(!ok){
    try{ const ta=document.createElement('textarea'); ta.value=text; ta.style.position='fixed'; ta.style.left='-9999px'; document.body.appendChild(ta); ta.focus(); ta.select(); ok=document.execCommand('copy'); ta.remove(); }catch(e){}
  }
  if(btn){ btn.innerHTML= ok?ICHECK:IFAIL; btn.classList.toggle('ok',ok); btn.classList.toggle('fail',!ok); clearTimeout(btn._t); btn._t=setTimeout(()=>{ btn.innerHTML=brief?IBRIEF:ICOPY; btn.classList.remove('ok','fail'); }, 1200); }
  toast(ok ? (brief ? '已复制 '+p.name+' 的简版数据' : '已复制 '+p.name+' 的全部数据') : '复制失败，请重试');
}
function rowHtml(p){
  const lv=p.level==null?'—':p.level;
  const low=(p.level!=null&&p.level<=30);
  const kd=Number(p.kd||0), kdPct=Math.max(5,Math.min(100,kd/2.2*100));
  const kdTip=p.kda!=null?`K/D ${f2(kd)} · KDA ${f2(p.kda)}`:`KD ${f2(kd)}`;
  const acsNum=Number(p.acs||0), adrNum=Number(p.adr||0);
  const wr=Number(p.winrate||0);
  const dots=(p.recent||[]).slice(0,5).map(b=>`<i class="dot ${b.won?'w':'l'}" title="${esc(fmtRec(b))}"></i>`).join('')||'<span class="formnone">—</span>';
  const ag=(p.agents||[]).slice(0,3).map(a=>esc(a.name)).join(' · ');
  const hnow=p.agent_now?`<span class="curhero" title="本局使用的英雄"><i>${esc(String(p.agent_now).charAt(0))}</i><em>本局英雄</em><b>${esc(p.agent_now)}</b></span>`:'';
  const ava=(p.name||'?').trim().charAt(0)||'?';
  return `<div class="row ${p.self?'self':''} ${selSubj===p.subject?'sel':''}" data-s="${esc(p.subject)}" tabindex="0" role="button" aria-pressed="${selSubj===p.subject?'true':'false'}">
    <div class="r-main">
      <div class="who"><span class="ava ${p.self?'self':''}">${esc(ava)}</span><span class="pname" title="${esc(p.name)}">${esc(p.name)}</span>${p.self?'<span class="tagself">自己</span>':''}${badgesHtml(p)}</div>
      <div class="r-rank"><span class="rank rk-${tierKey(p.tier_label)}">${esc(p.tier_label)}</span></div>
      <div class="r-lv num ${low?'low':''}">${esc(lv)}</div>
      <div class="r-kd ${kdClass(kd)}" title="${esc(kdTip)}"><span class="v">${f2(kd)}</span><i class="bar"><b style="width:${kdPct.toFixed(0)}%"></b></i></div>
      <div class="r-acs">${acsNum>0?f1(acsNum):'—'}</div>
      <div class="r-wr"><span class="v ${wr>=0.5?'g':'r'}">${pct(wr)}</span><span class="s">${p.games} 场</span></div>
      <div class="r-form">${dots}</div>
      <div class="r-cp"><button class="copybtn brief" data-s="${esc(p.subject)}" data-k="brief" title="复制简版：昵称 本局英雄 段位 KD 胜率 ACS 场次/胜场 等级" aria-label="复制简版数据">${IBRIEF}</button><button class="copybtn" data-s="${esc(p.subject)}" data-k="full" title="复制 ${esc(p.name)} 的全部数据" aria-label="复制全部数据">${ICOPY}</button></div>
    </div>
    <div class="r-sub">${hnow}<span>爆头率<b>${pct(p.hs)}</b></span><span>回合均伤<b>${adrNum>0?f1(adrNum):'—'}</b></span><span>击杀/死亡/助攻<b>${p.kills} / ${p.deaths} / ${p.assists}</b></span>${ag?`<span>常用特工<b>${ag}</b></span>`:''}</div>
  </div>`;
}
function renderTeam(tbId, avgKdId, avgAcsId, list){
  const tb=$(tbId);
  if(!list.length){ tb.innerHTML='<div class="r-empty">没有名单</div>'; $(avgKdId).textContent='—'; $(avgAcsId).textContent='—'; return; }
  let sk=0, nk=0, sa=0, na=0;
  list.forEach(p=>{
    const g=Number(p.games||0), kd=Number(p.kd||0), acs=Number(p.acs||0);
    if(g>0 || kd>0){ sk+=kd; nk++; }
    if(acs>0){ sa+=acs; na++; }
  });
  $(avgKdId).textContent=nk?f2(sk/nk):'—';
  $(avgAcsId).textContent=na?String(Math.round(sa/na)):'—';
  tb.innerHTML=list.map(rowHtml).join('');
}
function splitTeams(ps){
  const hasTeam=ps.some(p=>p.team===0||p.team===1);
  if(hasTeam) return [ps.filter(p=>(p.team|0)===0), ps.filter(p=>(p.team|0)===1)];
  return [ps.slice(0,5), ps.slice(5)];
}
function bindTablesOnce(){
  if(tableBound) return;
  tableBound=true;
  document.querySelectorAll('.tbody').forEach(box=>{
    box.onclick=(ev)=>{
      const b=ev.target.closest('button.copybtn');
      if(b){ ev.stopPropagation(); const p=(curData&&curData.players||[]).find(x=>x.subject===b.dataset.s); if(p) copyPlayer(p,b,b.dataset.k); return; }
      const r=ev.target.closest('.row'); if(!r) return;
      selectSubject(r.dataset.s);
    };
    box.onkeydown=(ev)=>{
      if(ev.key!=='Enter'&&ev.key!==' ') return;
      const r=ev.target.closest('.row'); if(!r) return;
      ev.preventDefault(); selectSubject(r.dataset.s);
    };
  });
}
function drawTable(){
  const tbB=$('tbBlue'), tbR=$('tbRed');
  const d=curData;
  const empty=!d||!d.players||!d.players.length;
  $('emptyAll').classList.toggle('hidden',!empty);
  $('teamBlue').classList.toggle('hidden',empty);
  $('teamRed').classList.toggle('hidden',empty);
  $('vsBadge').classList.toggle('hidden',empty);
  if(empty){
    tbB.innerHTML=''; tbR.innerHTML=''; drawDetail(); return;
  }
  const [blue,red]=splitTeams(d.players);
  renderTeam('tbBlue','avgKdBlue','avgAcsBlue',blue);
  renderTeam('tbRed','avgKdRed','avgAcsRed',red);
  bindTablesOnce();
  drawDetail();
}
function selectSubject(s){
  if(selSubj===s){ drawDetail(); }
  else{
    selSubj=s;
    document.querySelectorAll('.tbody .row').forEach(r=>{
      const on=r.dataset.s===selSubj;
      r.classList.toggle('sel', on);
      r.setAttribute('aria-pressed', on?'true':'false');
    });
    drawDetail();
  }
  const d=$('detail'); if(!d||d.classList.contains('empty')) return;
  const r=d.getBoundingClientRect();
  if(r.top>window.innerHeight-140 || r.top<60){
    const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
    d.scrollIntoView({behavior:reduce?'auto':'smooth',block:'start'});
  }
}
function sideOf(p){
  const ps=(curData&&curData.players)||[];
  if(ps.some(x=>x.team===0||x.team===1)) return (p.team|0)===1?'red':'blue';
  return ps.indexOf(p)>=5?'red':'blue';
}
function tile(k,v,cls,delay){ return `<div class="tile" style="animation-delay:${delay}ms"><div class="k">${k}</div><div class="v ${cls||''}">${esc(v)}</div></div>`; }
function drawDetail(){
  const el=$('detail');
  const p=(curData&&curData.players||[]).find(x=>x.subject===selSubj);
  if(!p){ el.className='card detail empty'; el.innerHTML='点上方任意一名玩家，这里会显示他的本局英雄、生涯、常用特工与最近对局。'; return; }
  const side=sideOf(p);
  el.className='card detail side-'+side;
  const kk=Number(p.kills||0), dd=Number(p.deaths||0), aa=Number(p.assists||0);
  const kd=Number(p.kd||0), wr=Number(p.winrate||0);
  const acsNum=Number(p.acs||0), adrNum=Number(p.adr||0);
  let h=`<div class="d-inner">`;
  h+=`<div class="d-head"><div><div class="d-eyebrow"><i></i>${side==='blue'?'蓝方':'红方'} · 选手档案</div>`+
     `<div class="d-name">${esc(p.name)}${p.self?'<span class="tagself">自己</span>':''}${badgesHtml(p)}</div></div>`+
     `<div class="d-facts"><span class="fact"><i>等级</i><b class="num">${p.level==null?'—':esc(p.level)}</b></span>`+
     `<span class="fact"><i>当前段位</i><b>${esc(p.tier_label)}</b></span>`+
     `<span class="fact"><i>生涯最高</i><b>${esc(p.max_tier_label||'—')}</b></span></div></div>`;
  if(p.agent_now){
    const m=p.match;
    let mh='';
    if(m&&m.k!=null){
      mh+=`<span class="nowitem"><em>本局战绩</em><b><i class="k">${esc(m.k)}</i>/<i class="d">${esc(m.d)}</i>/<i class="a">${esc(m.a)}</i></b></span>`+
          `<span class="nowtag ${m.won?'w':'l'}">${m.won?'胜':'负'}</span>`;
      const rd=Number(m.rounds||0), rw=Number(m.rounds_won||0);
      if(rd>0&&m.rounds_won!=null) mh+=`<span class="nowitem"><em>比分</em><b>${rw} : ${rd-rw}</b></span>`;
      if(m.map) mh+=`<span class="nowitem"><em>地图</em><b>${esc(mapCn(m.map))}</b></span>`;
    }
    h+=`<div class="nowbar"><span class="nowhero"><i>${esc(String(p.agent_now).charAt(0))}</i><em>本局英雄</em><b>${esc(p.agent_now)}</b></span>${mh}</div>`;
  }
  h+=`<div class="tiles">`
    + tile('场次',p.games,'',0)
    + tile('胜率',pct(wr),wr>=0.5?'g':'r',25)
    + tile('场均 KD',f2(kd),kdClass(kd),50)
    + tile('场均 ACS',acsNum>0?f1(acsNum):'—','',75)
    + tile('爆头率',pct(p.hs),'',100)
    + tile('回合均伤',adrNum>0?f1(adrNum):'—','',125)
    + `</div>`;
  const kdaTag=p.kda!=null?`<span class="kda-tag">KDA<b>${f2(p.kda)}</b></span>`:'';
  h+=`<div class="kda"><span class="lab">击杀 / 死亡 / 助攻</span>`+
     `<span class="nums"><span class="k">${kk}</span><em>/</em><span class="d">${dd}</span><em>/</em><span class="a">${aa}</span></span>`+
     `<div class="bar"><i class="k" style="flex:${Math.max(kk,0.02)} 1 0"></i><i class="d" style="flex:${Math.max(dd,0.02)} 1 0"></i><i class="a" style="flex:${Math.max(aa,0.02)} 1 0"></i></div>${kdaTag}</div>`;
  if(p.agents&&p.agents.length){
    h+=`<div class="agsec"><div class="d-label">常用特工 · 生涯<span class="cnt">${p.agents.length} 个</span></div><div class="agents">`+
       p.agents.map((a,i)=>`<div class="ag" style="animation-delay:${140+i*30}ms"><div class="agtop"><span class="ab">${esc(String(a.name||'?').charAt(0))}</span><b>${esc(a.name)}</b><span class="agm">${esc(a.games)} 场</span></div><div class="agstats"><span><i>胜率</i><b class="${Number(a.win_rate||0)>=0.5?'g':''}">${pct(a.win_rate)}</b></span><span><i>KDA</i><b>${f2(a.kda)}</b></span><span><i>ACS</i><b>${f1(a.acs)}</b></span></div></div>`).join('')+
       `</div></div>`;
  }
  if(p.recent&&p.recent.length){
    h+=`<div class="recentsec"><div class="d-label">最近对局<span class="cnt">${p.recent.length} 场</span></div><div class="mlist">`+p.recent.slice(0,10).map(b=>{
      let acs=''; if(b.score&&b.rounds){acs='ACS '+Math.round(Number(b.score)/Math.max(1,Number(b.rounds)));}
      return `<div class="mrow"><span class="mres ${b.won?'w':'l'}">${b.won?'胜':'负'}</span><span class="m-map">${esc(mapCn(b.map))}${b.agent_name?`<em>${esc(b.agent_name)}</em>`:''}</span><span class="m-time">${esc(short(b.time))}</span><span class="m-kda">${b.k}/${b.d}/${b.a}</span><span class="m-acs">${acs}</span></div>`;
    }).join('')+`</div></div>`;
  }
  h+=`</div>`;
  el.innerHTML=h;
}
async function post(u){ try{ await fetch(u,{method:'POST'}); }catch(e){} }
$('btnConnect').onclick=()=>post('/api/connect');
$('btnRefresh').onclick=()=>post('/api/refresh');
$('btnStop').onclick=()=>post('/api/stop');
$('btnPick').onclick=()=>post('/api/picklog');
$('btnQuit').onclick=async()=>{ try{ await fetch('/api/quit',{method:'POST'}); }catch(e){} setTimeout(()=>{ try{ window.close(); }catch(e){} }, 200); };
function applyState(s){
  const pill=$('pill'); pill.textContent=s.status||'未连接'; pill.title=s.error||s.status||'';
  pill.className='pill '+(s.state==='connected'?'ok':(s.state==='waiting'||s.state==='connecting'||s.state==='fetching'?'warn':(s.state==='error'?'err':'dim')));
  $('btnConnect').disabled=!!s.busy; $('btnRefresh').disabled=!!s.busy;
  $('btnConnect').className=s.connected?'':'primary';
  const b=$('banner');
  if(s.state==='waiting'){ b.className=''; b.innerHTML='请切到 <b>WeGame → 无畏契约</b> 页面，点左上角的 <b>↻</b>（刷新）一次 —— 只需一次，之后会自动出表。（想实时抓全员本局英雄，建议先连接再启动游戏）'; }
  else if(s.state==='connecting'){ b.className=''; b.innerHTML='正在启用本地数据桥（仅监听本机回环 + 域名白名单解密；断开或关闭窗口时自动还原）…'; }
  else if(s.state==='fetching'){ b.className=''; b.innerHTML='正在从 WeGame 查询本局玩家数据…'; }
  else if(s.state==='error' && s.error){ b.className='err'; b.textContent=s.error; }
  else b.className='hidden';
  $('meta').textContent=s.info||'';
  if(s.data && s.data.fetched_at!==curFetched){
    curFetched=s.data.fetched_at; curData=s.data;
    const ps=s.data.players||[];
    if(!selSubj || !ps.some(p=>p.subject===selSubj)) selSubj=(ps[0]||{}).subject||null;
    drawTable();
  }
}
const hd=document.querySelector('header');
const HOST=!!(window.chrome&&window.chrome.webview&&window.chrome.webview.postMessage);
if(HOST){
  $('wctl').classList.remove('hidden');
  $('btnQuit').classList.add('hidden');
  $('btnMin').onclick=()=>window.chrome.webview.postMessage('min');
  $('btnClose').onclick=()=>window.chrome.webview.postMessage('close');
  hd.addEventListener('pointerdown',ev=>{
    if(ev.button!==0) return;
    if(ev.target.closest('button,.pill')) return;
    window.chrome.webview.postMessage('drag');
  });
}
addEventListener('scroll',()=>{ hd.classList.toggle('scrolled', window.scrollY>4); },{passive:true});
async function poll(){
  let ms=800;
  try{
    const r=await fetch('/api/state?v='+encodeURIComponent(curFetched||0));
    const s=await r.json();
    applyState(s);
    if(s.state==='connecting'||s.state==='waiting'||s.state==='fetching'||s.busy) ms=350;
  }catch(e){ ms=1000; }
  setTimeout(poll, ms);
}
poll();
</script>
</body>
</html>"""


def kill_edge_profile():
    """关掉本程序专用 Edge 配置（edge_profile）的窗口/进程。"""
    if os.name != "nt":
        return
    try:
        prof = str(DATA_DIR / "edge_profile").replace("'", "''")
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
             "Where-Object { $_.CommandLine -like '*%s*' } | "
             "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" % prof],
            capture_output=True, creationflags=NO_WINDOW, timeout=15)
    except Exception:
        pass


def _shell_dir():
    """自带 WebView2 窗口宿主（shell 目录）的路径；没有就返回 None。"""
    cands = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        cands.append(Path(base) / "shell")
    try:
        cands.append(Path(__file__).resolve().parent / "shell")
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        try:
            cands.append(Path(sys.executable).resolve().parent / "shell")
        except Exception:
            pass
    for p in cands:
        if (p / "VacShell.exe").exists():
            return p
    return None


_SINGLE_MUTEX = None


def _acquire_single_instance():
    """同数据目录单实例保护：防止双击两次互相覆盖代理快照或互杀进程。"""
    global _SINGLE_MUTEX
    if os.name != "nt" or "--demo" in sys.argv:
        return True
    try:
        key = hashlib.sha1(str(DATA_DIR.resolve()).lower().encode("utf-8")).hexdigest()[:12]
        name = "Local\\ValorantCNLive_Inst_" + key
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.CreateMutexW(None, False, name)
        err = ctypes.get_last_error()
        if h and err == 183:  # ERROR_ALREADY_EXISTS
            try:
                k32.CloseHandle(h)
            except Exception:
                pass
            try:
                u32 = ctypes.windll.user32
                hwnd = u32.FindWindowW(None, "同局全员战绩")
                if hwnd:
                    u32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    u32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return False
        _SINGLE_MUTEX = h
    except Exception:
        pass
    return True


def kill_shell(proc=None):
    """仅关闭当前实例拉起的自带窗口宿主进程，不误杀其他实例。"""
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
    except Exception:
        pass


def launch_shell(url, width=998, height=628):
    """用自带的 WebView2 无边框圆角窗口打开界面；不可用或失败返回 None（交回 Edge）。"""
    if os.name != "nt" or "--browser" in sys.argv:
        return None
    sd = _shell_dir()
    if not sd:
        return None
    data = DATA_DIR / "webview2"
    try:
        data.mkdir(parents=True, exist_ok=True)
        for f in ("shell_ok.txt", "shell_err.txt"):
            try:
                (data / f).unlink()
            except Exception:
                pass
    except Exception:
        pass
    try:
        proc = subprocess.Popen([str(sd / "VacShell.exe"), "--url", url,
                                 "--width", str(width), "--height", str(height),
                                 "--ppid", str(os.getpid()),
                                 "--data", str(data)], cwd=str(sd))
    except Exception:
        return None
    t0 = time.time()
    while time.time() - t0 < 10:
        if (data / "shell_ok.txt").exists():
            return proc
        if proc.poll() is not None:
            return None
        time.sleep(0.12)
    try:
        proc.kill()
    except Exception:
        pass
    return None


def run_gui():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit
    import webbrowser

    if not _acquire_single_instance():
        return

    # 启动第一步就把自身 exe 缓存到固定目录，之后再被移动/隔离也不影响数据桥启动
    try:
        ensure_runner()
    except Exception:
        pass

    class WebApp:
        def __init__(self):
            self.bridge = Bridge(log=self.log)
            self.logs = deque(maxlen=400)
            self.state = "idle"
            self.status = "未连接"
            self.error_msg = ""
            self.data = None
            self.connected = False
            self.busy = False
            self.stop_flag = False
            self.gen = 0
            self.last_subs = []
            self._fetched_mid = ""
            self._fetched_subs = set()
            self._last_fail_at = 0.0
            self.log_path = detect_log_path()
            self.last_poll = 0.0
            self.ui_was_seen = False
            self.httpd = None
            self.shell_proc = None
            self.lock = threading.Lock()
            self._bridge_lock = threading.Lock()

        def log(self, msg):
            self.logs.append(time.strftime("[%H:%M:%S] ") + msg)

        def snapshot(self, client_v=""):
            self.last_poll = time.time()
            self.ui_was_seen = True
            if self.data:
                m_part = (" · " + self.data["map_name"]) if self.data.get("map_name") else ""
                lv_part = " · 实时抓包 ✓" if self.data.get("live_active") else ""
                info = "%s%s%s · %d 人 · 更新 %s ｜ 日志：%s" % (
                    self.data.get("season_name") or "—", m_part, lv_part, len(self.data.get("players") or []),
                    time.strftime("%H:%M:%S", time.localtime(self.data.get("fetched_at") or 0)), self.log_path)
                fetched_at = self.data.get("fetched_at") or 0
            else:
                info = "日志：%s ｜ 日志里最近一局名单：%d 人" % (self.log_path, len(self.last_subs))
                fetched_at = 0
            same = bool(client_v and fetched_at and str(client_v) == str(fetched_at))
            out = {"state": self.state, "status": self.status, "error": self.error_msg,
                   "connected": self.connected, "busy": self.busy, "info": info,
                   "fetched_at": fetched_at}
            if same:
                out["unchanged"] = True
            else:
                out["data"] = self.data
            return out

        def boot(self):
            try:
                self.bridge.cleanup_leftover()
            except Exception:
                pass
            self.last_subs = recent_subjects(self.log_path)
            self.log("程序就绪。流程：点 ① 连接 WeGame 数据源 → 按提示在 WeGame 里点一次刷新 → 自动出表。")
            if "--demo" in sys.argv:
                demo_file = RESULT_FILE
                di = sys.argv.index("--demo")
                if di + 1 < len(sys.argv) and os.path.isfile(sys.argv[di + 1]):
                    demo_file = Path(sys.argv[di + 1])
                if demo_file.exists():
                    try:
                        self.data = json.loads(demo_file.read_text(encoding="utf-8"))
                        self.status = "演示数据（未连接）"
                        self.log("已载入演示结果（demo 模式，不访问网络）")
                    except Exception as e:
                        self.log("载入演示结果失败: %s" % e)
            threading.Thread(target=self._poll_loop, daemon=True).start()

        def _poll_loop(self):
            last_sig = None
            last_live_sig = None
            while True:
                time.sleep(0.5)
                try:
                    if not (self.connected and not self.busy):
                        continue
                    try:
                        stt = os.stat(self.log_path)
                        sig = (stt.st_mtime_ns, stt.st_size)
                    except Exception:
                        sig = None
                    try:
                        stl = os.stat(LIVE_FILE)
                        lsig = (stl.st_mtime_ns, stl.st_size)
                    except Exception:
                        lsig = None
                    retry_due = bool(self._last_fail_at and (time.time() - self._last_fail_at >= 12.0))
                    if sig == last_sig and lsig == last_live_sig and not retry_due:
                        continue
                    linfo = log_match_info(self.log_path)
                    cur_mid = linfo.get("match_id") or ""
                    live = load_live_match(linfo.get("pregame_local") or "",
                                           linfo.get("pregame_epoch") or 0.0,
                                           match_id=cur_mid)
                    wanted = set(str(x).lower() for x in (linfo.get("subjects") or []) if x)
                    if linfo.get("self_subject"):
                        wanted.add(linfo["self_subject"].lower())
                    if live and (cur_mid or any(s in wanted for s in live) or not wanted):
                        wanted.update(live.keys())
                    else:
                        live = {}

                    need_query = False
                    if wanted:
                        if cur_mid and cur_mid != self._fetched_mid:
                            need_query = True
                        elif not self.data:
                            need_query = True
                        elif wanted - self._fetched_subs:
                            need_query = True

                    if need_query:
                        # 若刚刚刷新失败，至少间隔 12 秒再自动重试，避免持续刷屏报错
                        if self._last_fail_at and time.time() - self._last_fail_at < 12.0:
                            continue
                        last_sig = sig
                        last_live_sig = lsig
                        self.log("检测到新的对局或名单变化（%d 人），自动刷新…" % len(wanted))
                        self.start_refresh(force=False)
                        continue

                    last_sig = sig
                    last_live_sig = lsig
                    # 同一局名单没变，但日志或抓包补齐了新英雄/分队/地图 → 零请求即时补全到界面
                    if self.data and (not cur_mid or cur_mid == (self.data.get("match_id") or "")):
                        if Bridge.patch_match_inplace(self.data, linfo, live):
                            try:
                                RESULT_FILE.write_text(json.dumps(self.data, ensure_ascii=False, indent=1),
                                                       encoding="utf-8")
                            except Exception:
                                pass
                            self.status = "已更新 ✓ %s" % time.strftime("%H:%M:%S")
                            self.log("已实时补全本局英雄/地图数据。")
                except Exception:
                    pass

        def start_connect(self):
            if self.connected:
                return self.start_refresh(force=True)
            with self.lock:
                if self.busy:
                    return False
                self.busy = True
                self.stop_flag = False
                self.gen += 1
                gen = self.gen
            self.error_msg = ""
            self.state = "connecting"
            self.status = "正在启用数据桥…"
            threading.Thread(target=self._connect_job, args=(gen,), daemon=True).start()
            return True

        def _is_aborted(self, gen):
            return self.stop_flag or self.gen != gen

        def _connect_job(self, gen):
            try:
                b = self.bridge
                with self._bridge_lock:
                    if self._is_aborted(gen):
                        return
                    b.start_mitm()
                    if self._is_aborted(gen):
                        b.stop()
                        return
                    b.install_ca()
                    if self._is_aborted(gen):
                        b.stop()
                        return
                    since = time.time() - 2
                    b.set_proxy_on()
                    if self._is_aborted(gen):
                        b.stop()
                        return
                self.connected = False
                self.state = "waiting"
                self.status = "等待 WeGame 页面刷新…"
                self.log("请切到 WeGame → 无畏契约 页面，点左上角 ↻ 刷新一次（只需一次）。")
                ok = b.wait_agent(since, timeout=300, stop_flag=lambda: self._is_aborted(gen))
                if not ok:
                    if self._is_aborted(gen):
                        return
                    self.error_msg = "等待超时：未检测到 WeGame 页面刷新，请在 WeGame 无畏契约页点一次 ↻ 后重新点击「连接数据源」。"
                    self.state = "error"
                    self.status = "等待超时"
                    self.log(self.error_msg)
                    return
                if self._is_aborted(gen):
                    return
                self.connected = True
                self.state = "connected"
                self.status = "WeGame 已连接 ✓"
                self.log("WeGame 页面已接入，开始读取本局名单并查询…")
                self._fetch_sync(gen)
            except Exception as e:
                if self._is_aborted(gen):
                    return
                self.error_msg = str(e)
                self.state = "error"
                self.status = "连接出错"
                self.log("错误: %s" % e)
            finally:
                with self.lock:
                    if self.gen == gen:
                        self.busy = False

        def start_refresh(self, force=False):
            if not self.connected:
                return self.start_connect()
            with self.lock:
                if self.busy:
                    return False
                self.busy = True
                gen = self.gen
            self.error_msg = ""
            threading.Thread(target=self._refresh_job, args=(gen, bool(force)), daemon=True).start()
            return True

        def _refresh_job(self, gen, force=False):
            try:
                self._fetch_sync(gen, force=force)
            except Exception as e:
                if self._is_aborted(gen):
                    return
                self._last_fail_at = time.time()
                self.log("刷新出错: %s" % e)
                self.error_msg = "刷新出错：%s" % e
                self.state = "error"
                self.status = "刷新出错"
            finally:
                with self.lock:
                    if self.gen == gen:
                        self.busy = False

        def _fetch_sync(self, gen, force=False):
            linfo = log_match_info(self.log_path)
            subs = list(linfo["subjects"])
            live = load_live_match(linfo.get("pregame_local") or "",
                                   linfo.get("pregame_epoch") or 0.0,
                                   match_id=linfo.get("match_id") or "")
            if live and (linfo.get("match_id") or any(s in live for s in subs) or not subs):
                for s in live:
                    if s not in subs:
                        subs.append(s)
            if not subs:
                self.log("日志与抓包里都还没找到对局名单。请先进入一局。")
                self.error_msg = ""
                self.state = "connected"
                self.status = "暂无对局名单"
                return
            if self._is_aborted(gen):
                return
            self.error_msg = ""
            self.state = "fetching"
            self.status = "正在查询 %d 名玩家…" % len(subs)
            self.log("最近一局名单 %d 人，开始查询…" % len(subs))
            try:
                seen = RUNTIME_DIR / "agent_seen.txt"
                if (not seen.exists()) or time.time() - seen.stat().st_mtime > 20:
                    self.log("提示：WeGame 页面已超过 20 秒没有响应，正在尝试等它自动恢复；"
                             "如果浏览器把助手页休眠了，刷新一下 WeGame 页面即可。")
            except Exception:
                pass
            data = self.bridge.query_all(subs, log_info=linfo,
                                         stop_flag=lambda: self._is_aborted(gen),
                                         force_refresh=force)
            if self._is_aborted(gen):
                return
            self.data = data
            self.last_subs = subs
            self._fetched_mid = linfo.get("match_id") or ""
            self._fetched_subs = set(p["subject"] for p in (data.get("players") or []))
            self._last_fail_at = 0.0
            try:
                RESULT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception:
                pass
            self.error_msg = ""
            self.state = "connected"
            self.status = "已更新 ✓ %s" % time.strftime("%H:%M:%S")
            hits = int(data.get("cache_hits") or 0)
            tot = len(data["players"])
            if hits > 0:
                self.log("已更新 %d 名玩家数据（命中本机缓存 %d 人，实查 %d 人）。" % (tot, hits, max(0, tot - hits)))
            else:
                self.log("已更新 %d 名玩家数据。" % tot)

        def pick_log(self):
            """弹系统文件选择框，手动指定 ShooterGame.log（找不到日志的机器用）。"""
            def job():
                try:
                    out_file = DATA_DIR / "picked_log.txt"
                    try:
                        out_file.unlink()
                    except Exception:
                        pass
                    ps = (
                        "Add-Type -AssemblyName System.Windows.Forms; "
                        "$o = New-Object System.Windows.Forms.Form; $o.TopMost = $true; "
                        "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                        "$d.Title = 'Select ShooterGame.log  (VALORANT\\live\\ShooterGame\\Saved\\Logs)'; "
                        "$d.Filter = 'ShooterGame.log|ShooterGame.log|All files|*.*'; "
                        "if ($d.ShowDialog($o) -eq [System.Windows.Forms.DialogResult]::OK) { "
                        "[IO.File]::WriteAllText('%s', $d.FileName, (New-Object Text.UTF8Encoding($false))) }"
                        % str(out_file).replace("'", "''")
                    )
                    subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                                   capture_output=True, timeout=600, creationflags=NO_WINDOW)
                    if out_file.exists():
                        p = Path(out_file.read_text(encoding="utf-8").strip())
                        if p.exists():
                            self.log_path = p
                            c = cfg_load()
                            c["log_path"] = str(p)
                            cfg_save(c)
                            self.last_subs = recent_subjects(p)
                            self.log("日志路径已设为: %s（最近一局名单 %d 人）" % (p, len(self.last_subs)))
                        else:
                            self.log("所选文件不存在: %s" % p)
                except Exception as e:
                    self.log("选择日志文件失败: %s" % e)
            threading.Thread(target=job, daemon=True).start()

        def request_stop(self):
            with self.lock:
                self.gen += 1
                my_gen = self.gen
                self.stop_flag = True
                self.connected = False
                self.busy = True
            self.error_msg = ""
            self.state = "connecting"
            self.status = "正在断开并还原…"

            def job():
                try:
                    with self._bridge_lock:
                        self.bridge.stop()
                except Exception as e:
                    self.log("停止出错: %s" % e)
                finally:
                    with self.lock:
                        if self.gen == my_gen:
                            self.connected = False
                            self.stop_flag = False
                            self.busy = False
                            self.error_msg = ""
                            self.state = "idle"
                            self.status = "已断开 · 系统代理与证书已还原"
                    self.log("已停止代理桥，系统代理与证书已还原。")
            threading.Thread(target=job, daemon=True).start()

        def shutdown(self):
            with self.lock:
                self.gen += 1
                self.stop_flag = True

            def job():
                try:
                    with self._bridge_lock:
                        self.bridge.stop()
                except Exception:
                    pass
                try:
                    kill_edge_profile()
                except Exception:
                    pass
                try:
                    kill_shell(self.shell_proc)
                except Exception:
                    pass
                try:
                    self.httpd.shutdown()
                except Exception:
                    pass
                try:
                    (DATA_DIR / "ui_port.txt").unlink()
                except Exception:
                    pass
                time.sleep(0.25)
                os._exit(0)
            threading.Thread(target=job, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        server_version = "ValorantCNLive/1.0"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(data)
            except Exception:
                pass

        def do_GET(self):
            parts = urlsplit(self.path)
            path = parts.path
            if path in ("/", "/index.html"):
                self._send(200, HTML, "text/html; charset=utf-8")
            elif path == "/api/state":
                qs = parse_qs(parts.query)
                v = (qs.get("v") or [""])[0]
                self._send(200, json.dumps(self.server.app.snapshot(v), ensure_ascii=False))
            elif path == "/api/logs":
                self._send(200, json.dumps({"logs": list(self.server.app.logs)}, ensure_ascii=False))
            else:
                self._send(404, '{"ok":false}')

        def do_POST(self):
            path = self.path.split("?")[0]
            app = self.server.app
            if path == "/api/connect":
                self._send(200, json.dumps({"ok": app.start_connect()}))
            elif path == "/api/refresh":
                self._send(200, json.dumps({"ok": app.start_refresh(force=True)}))
            elif path == "/api/stop":
                app.request_stop()
                self._send(200, '{"ok":true}')
            elif path == "/api/picklog":
                app.pick_log()
                self._send(200, '{"ok":true}')
            elif path == "/api/quit":
                self._send(200, '{"ok":true}')
                app.shutdown()
            else:
                self._send(404, '{"ok":false}')

    app = WebApp()
    app.boot()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    httpd.app = app
    app.httpd = httpd
    port = httpd.server_address[1]
    url = "http://127.0.0.1:%d/" % port
    try:
        (DATA_DIR / "ui_port.txt").write_text(str(port), encoding="utf-8")
    except Exception:
        pass

    edge = None
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            edge = p
            break
    try:
        app.shell_proc = launch_shell(url)
        if app.shell_proc is not None:
            pass  # 自带圆角窗口宿主
        elif edge and "--browser" not in sys.argv:
            profile = DATA_DIR / "edge_profile"
            profile.mkdir(parents=True, exist_ok=True)
            subprocess.Popen([edge, "--app=" + url, "--user-data-dir=%s" % profile,
                              "--window-size=998,628", "--no-first-run", "--no-default-browser-check",
                              "--disable-extensions", "--disable-features=msEdgeSidebarV2"],
                             creationflags=NO_WINDOW if os.name == "nt" else 0)
        else:
            webbrowser.open(url)
    except Exception:
        webbrowser.open(url)

    def idle_watch():
        while True:
            time.sleep(2)
            # 自带窗口宿主直接监测子进程存活，避免窗口最小化时 Chromium 节流 JS 定时器导致误杀退出
            if app.shell_proc is not None:
                if app.shell_proc.poll() is not None:
                    app.log("界面窗口已关闭，程序退出并还原系统。")
                    app.shutdown()
                    return
            elif app.ui_was_seen and time.time() - app.last_poll > 180:
                app.log("界面窗口长时间无响应，程序退出并还原系统。")
                app.shutdown()
                return
    threading.Thread(target=idle_watch, daemon=True).start()

    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        try:
            app.bridge.stop()
        except Exception:
            pass


if __name__ == "__main__":
    if "--mitmdump" in sys.argv:
        # exe 自带 mitmproxy：同进程以 mitmdump 模式运行（由主界面进程拉起）
        sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "--mitmdump"]
        if sys.stdout is None or sys.stderr is None:
            try:
                lp = os.environ.get("VACNL_MITM_LOG")
                f = open(lp, "a", encoding="utf-8", errors="replace", buffering=1) if lp else open(os.devnull, "w")
            except Exception:
                f = open(os.devnull, "w")
            if sys.stdout is None:
                sys.stdout = f
            if sys.stderr is None:
                sys.stderr = f
        from mitmproxy.tools.main import mitmdump
        sys.exit(mitmdump() or 0)
    if "--selftest" in sys.argv:
        sys.exit(selftest() or 0)
    try:
        run_gui()
    except Exception:
        import traceback
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            (DATA_DIR / "ui_error.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise