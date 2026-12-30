#!/usr/bin/python3
# -*- coding: utf-8 -*-
# @tuna.name 记录电影
# @tuna.subtitle 豆瓣查询，生成 COOF2026 待填记录
# @tuna.icon symbol:film
# @tuna.mode inline
# @tuna.input arguments
# @tuna.output text
#
# Tuna 里的用法（片名在前、脚本在后）：
#   1. 按 . 进入 Text Mode，输入片名   2. 动作选「Send to Script」
#   3. 目标选「记录电影」               4. 回车
# 或者：先复制片名，再对「记录电影」直接回车（脚本会读剪贴板）。
#
# 片名支持：沙丘 2021 / 周处除三害 / dune / matrix / id:3001114
#
# 命令行：
#   ./coof-movie.py 沙丘 2021
#   ./coof-movie.py --set-notion-token <token>   配置 Notion
#   ./coof-movie.py --notion-schema              看数据库字段
#   ./coof-movie.py --no-notion --no-open 沙丘    只查豆瓣

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

HOME = os.path.expanduser("~")
DATA_DIR = os.path.join(HOME, ".coof-movie")
RECORDS_DIR = os.path.join(DATA_DIR, "records")

DESKTOP_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/17.0 Safari/605.1.15")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

SUGGEST_URL = "https://movie.douban.com/j/subject_suggest"
ABSTRACT_URL = "https://movie.douban.com/j/subject_abstract"
REXXAR_SEARCH_URL = "https://m.douban.com/rexxar/api/v2/search"
REXXAR_MOVIE_URL = "https://m.douban.com/rexxar/api/v2/movie/%s"

# 两次请求之间的最小间隔，避免触发豆瓣频控
MIN_GAP = 1.2
_last_request = [0.0]

USAGE = """⚠️ 这次运行没有收到片名。

Tuna 里正确的用法是「片名在前，脚本在后」：

  1. 打开 Tuna，按 . 进入 Text Mode，输入片名（如 奥本海默 2023）
  2. 按 Tab 到动作栏，选「Send to Script」
  3. 按 Tab 到目标栏，选「记录电影」，回车

  （别把脚本当第一栏再选 Run with Input —— 那个动作要你挑一个
    已存在的输入项，第三栏不接受现打的字。）

最省事的办法：先复制片名，再对「记录电影」直接回车，脚本会读剪贴板。

片名可以这样写：

  沙丘 2021          带年份，用来消歧
  周处除三害          中文名
  dune / matrix     英文名
  id:3001114        直接指定豆瓣条目

匹配到多部时会列出候选，带上年份再跑一次即可。
结果会自动复制到剪贴板，并在默认浏览器打开豆瓣页面。

命令行参数（Tuna 里用不到）：
  --refresh     忽略本地缓存重新抓
  --no-open     不要打开浏览器
  --no-picker   歧义时直接取最高分，不列候选
  --picker      改用弹窗选择（Tuna 下调起的弹窗不一定可见）
  --ask         无输入时弹输入框（同上）"""


DEBUG_LOG = os.path.join(DATA_DIR, "debug.log")


def log(msg):
    sys.stderr.write("[coof] %s\n" % msg)
    sys.stderr.flush()
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(DEBUG_LOG, "a", encoding="utf-8") as fh:
            fh.write("%s  %s\n" % (datetime.now().strftime("%H:%M:%S"), msg))
    except Exception:  # noqa: BLE001 - 日志本身绝不能影响主流程
        pass


def http_json(url, ua, referer, timeout=20):
    """GET 一个 JSON 接口，失败返回 None。"""
    gap = MIN_GAP - (time.time() - _last_request[0])
    if gap > 0:
        time.sleep(gap)
    req = urllib.request.Request(url, headers={
        "User-Agent": ua,
        "Referer": referer,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - 网络问题一律降级处理
        log("请求失败 %s: %s" % (url, exc))
        return None
    finally:
        _last_request[0] = time.time()
    try:
        return json.loads(raw)
    except ValueError:
        log("返回不是 JSON（可能被反爬拦截）: %s" % raw[:120])
        return None


# ---------------------------------------------------------------- 搜索


def search_suggest(query):
    """主搜索：豆瓣联想接口。"""
    url = SUGGEST_URL + "?" + urllib.parse.urlencode({"q": query})
    data = http_json(url, DESKTOP_UA, "https://movie.douban.com/")
    if not isinstance(data, list):
        return []
    out = []
    for it in data:
        if not it.get("id"):
            continue
        out.append({
            "id": str(it["id"]),
            "title": (it.get("title") or "").strip(),
            "original": (it.get("sub_title") or "").strip(),
            "year": (it.get("year") or "").strip(),
            "poster": it.get("img") or "",
            "type": it.get("type") or "",
            "episode": str(it.get("episode") or ""),
            "source": "suggest",
        })
    return out


def search_rexxar(query):
    """备用搜索：移动端接口。"""
    url = REXXAR_SEARCH_URL + "?" + urllib.parse.urlencode(
        {"q": query, "type": "movie", "count": 12, "start": 0})
    data = http_json(url, MOBILE_UA, "https://m.douban.com/search/")
    if not isinstance(data, dict):
        return []
    items = (data.get("subjects") or {}).get("items") or []
    out = []
    for it in items:
        target = it.get("target") or {}
        if not target.get("id"):
            continue
        out.append({
            "id": str(target["id"]),
            "title": (target.get("title") or "").strip(),
            "original": "",
            "year": str(target.get("year") or "").strip(),
            "poster": target.get("cover_url") or "",
            "type": it.get("target_type") or "",
            "episode": "",
            "rating": (target.get("rating") or {}).get("value"),
            "source": "rexxar",
        })
    return [c for c in out if c["type"] in ("movie", "tv")]


def score_candidate(cand, title, year):
    s = 0
    t = cand["title"]
    o = cand.get("original") or ""
    q = title.strip()
    if q:
        if t == q:
            s += 100
        elif t.startswith(q) or q.startswith(t):
            s += 55
        elif q in t:
            s += 30
        if o:
            if o.lower() == q.lower():
                s += 90
            elif q.lower() in o.lower():
                s += 35
    if year:
        if cand.get("year") == str(year):
            s += 80
        elif cand.get("year"):
            s -= 25
    if cand.get("type") == "movie":
        s += 10
    if cand.get("episode"):
        s -= 40  # 剧集单集条目，一般不是想找的
    return s


def rank(candidates, title, year):
    seen = {}
    for c in candidates:
        key = c["id"]
        if key not in seen:
            seen[key] = c
        else:
            # 合并不同来源的字段
            for k, v in c.items():
                if v and not seen[key].get(k):
                    seen[key][k] = v
    ranked = list(seen.values())
    for c in ranked:
        c["_score"] = score_candidate(c, title, year)
    ranked.sort(key=lambda c: (-c["_score"], c.get("year") or ""))
    return ranked


# ---------------------------------------------------------------- 详情


def fetch_detail(subject_id):
    """详情：优先移动端接口，失败退回 abstract。"""
    data = http_json(REXXAR_MOVIE_URL % subject_id, MOBILE_UA,
                     "https://m.douban.com/movie/subject/%s/" % subject_id)
    if isinstance(data, dict) and data.get("title"):
        rating = data.get("rating") or {}
        return {
            "douban_id": str(data.get("id") or subject_id),
            "title": data.get("title") or "",
            "original_title": data.get("original_title") or "",
            "year": str(data.get("year") or ""),
            "aka": data.get("aka") or [],
            "directors": [d.get("name") for d in (data.get("directors") or []) if d.get("name")],
            "actors": [a.get("name") for a in (data.get("actors") or []) if a.get("name")],
            "genres": data.get("genres") or [],
            "countries": data.get("countries") or [],
            "languages": data.get("languages") or [],
            "pubdate": data.get("pubdate") or [],
            "durations": data.get("durations") or [],
            "rating": rating.get("value"),
            "rating_count": rating.get("count"),
            "intro": (data.get("intro") or "").strip(),
            "poster": ((data.get("pic") or {}).get("large")
                       or (data.get("pic") or {}).get("normal") or ""),
            "url": data.get("url") or ("https://movie.douban.com/subject/%s/" % subject_id),
            "is_tv": bool(data.get("is_tv")),
            "source": "rexxar",
        }

    log("详情接口失败，退回 subject_abstract")
    url = ABSTRACT_URL + "?" + urllib.parse.urlencode({"subject_id": subject_id})
    data = http_json(url, DESKTOP_UA, "https://movie.douban.com/")
    subj = (data or {}).get("subject") or {}
    if not subj.get("title"):
        return None
    title = subj.get("title") or ""
    m = re.match(r"^(.*?)\s*(?:[‎\s]*\((\d{4})\))?$", title)
    return {
        "douban_id": str(subject_id),
        "title": (m.group(1) if m else title).strip(),
        "original_title": "",
        "year": (m.group(2) if m and m.group(2) else ""),
        "aka": [],
        "directors": [],
        "actors": [],
        "genres": [],
        "countries": [],
        "languages": [],
        "pubdate": [],
        "durations": [],
        "rating": float(subj["rate"]) if subj.get("rate") else None,
        "rating_count": None,
        "intro": ((subj.get("short_comment") or {}).get("content") or "").strip(),
        "poster": "",
        "url": subj.get("url") or ("https://movie.douban.com/subject/%s/" % subject_id),
        "is_tv": False,
        "source": "abstract",
    }


# ---------------------------------------------------------------- 交互


def osascript(script):
    try:
        proc = subprocess.run(["/usr/bin/osascript"], input=script,
                              capture_output=True, text=True, timeout=600)
    except Exception as exc:  # noqa: BLE001
        log("osascript 失败: %s" % exc)
        return None
    if proc.returncode != 0:
        log("osascript 返回 %s: %s" % (proc.returncode, proc.stderr.strip()[:200]))
        return None
    return proc.stdout.strip()


def applescript_str(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def ask_text():
    out = osascript(
        'display dialog "输入电影名（可以带年份或英文名）：" '
        'default answer "" with title "记录电影" buttons {"取消", "查询"} default button "查询"\n'
        'if button returned of result is "取消" then\n'
        '  return "CANCELLED"\n'
        'end if\n'
        'return text returned of result\n')
    return None if out in (None, "CANCELLED") else out


def candidate_label(c):
    label = c["title"]
    if c.get("year"):
        label += " (%s)" % c["year"]
    if c.get("original"):
        label += " · %s" % c["original"]
    if c.get("rating"):
        label += " · %s分" % c["rating"]
    return label


def picker_script(candidates):
    lines = [candidate_label(c) for c in candidates[:9]]
    return ("with timeout of 180 seconds\n"
            "set opts to {%s}\n"
            "set c to choose from list opts with title \"选择电影\" "
            "with prompt \"匹配到多部，选一个：\" default items {item 1 of opts}\n"
            "end timeout\n"
            "if c is false then\n  return \"CANCELLED\"\nend if\n"
            "return item 1 of c\n") % ", ".join(applescript_str(l) for l in lines)


def candidates_text(ranked, query):
    """非阻塞地列出候选，让用户带年份重跑。"""
    lines = ["《%s》匹配到多部，带上年份再跑一次就能精确命中：" % query, ""]
    for c in ranked[:8]:
        hint = ("%s %s" % (c["title"], c.get("year") or "")).strip()
        lines.append("  %-32s → 输入「%s」" % (candidate_label(c), hint))
    return "\n".join(lines)


def pick(candidates):
    """弹选择框让用户挑一个（需 --picker，默认不用，避免卡在看不见的模态框上）。"""
    lines = [candidate_label(c) for c in candidates[:9]]
    choice = osascript(picker_script(candidates))
    if choice == "CANCELLED":
        return None
    if choice is None:
        # 选择框弹不出来（权限/超时/非图形会话），别卡住，直接取最高分
        log("选择框不可用，自动取最高分")
        return candidates[0]
    for c, line in zip(candidates[:9], lines):
        if line == choice:
            return c
    return candidates[0]


# ---------------------------------------------------------------- 输出


def humanize(rec):
    lines = []
    title = rec["title"]
    if rec.get("original_title") and rec["original_title"] != title:
        title += " " + rec["original_title"]
    if rec.get("year"):
        title += " (%s)" % rec["year"]
    lines.append("🎬 《%s》" % rec["title"] if not rec.get("year") else "🎬 %s" % title)
    if rec.get("rating"):
        cnt = " (%d 人评价)" % rec["rating_count"] if rec.get("rating_count") else ""
        lines.append("豆瓣评分：%s%s" % (rec["rating"], cnt))
    def add(label, value):
        if value:
            lines.append("%s：%s" % (label, value))
    add("导演", " / ".join(rec.get("directors") or []))
    add("主演", " / ".join((rec.get("actors") or [])[:8]))
    add("类型", " / ".join(rec.get("genres") or []))
    add("制片国家/地区", " / ".join(rec.get("countries") or []))
    add("语言", " / ".join(rec.get("languages") or []))
    add("上映日期", " / ".join(rec.get("pubdate") or []))
    add("片长", " / ".join(rec.get("durations") or []))
    add("又名", " / ".join((rec.get("aka") or [])[:4]))
    add("豆瓣链接", rec.get("url"))
    add("海报", rec.get("poster"))
    intro = rec.get("intro") or ""
    if intro:
        lines.append("简介：%s" % (intro[:400] + ("…" if len(intro) > 400 else "")))
    return "\n".join(lines)


def clipboard_text():
    """读剪贴板；只有「一行、不太长」的文本才当作片名，否则返回 None。"""
    try:
        proc = subprocess.run(["/usr/bin/pbpaste"], capture_output=True, timeout=5)
        text = proc.stdout.decode("utf-8", "replace").strip()
    except Exception as exc:  # noqa: BLE001
        log("读剪贴板失败: %s" % exc)
        return None
    if not text or len(text) > 80 or "\n" in text:
        return None
    return text


def copy_to_clipboard(text):
    try:
        subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), timeout=10)
        return True
    except Exception as exc:  # noqa: BLE001
        log("写剪贴板失败: %s" % exc)
        return False


def notify(message, title="记录电影"):
    script = ('display notification %s with title %s'
              % (applescript_str(message), applescript_str(title)))
    try:
        subprocess.run(["/usr/bin/osascript", "-e", script],
                       capture_output=True, timeout=10)
    except Exception as exc:  # noqa: BLE001
        log("通知失败: %s" % exc)


def open_in_browser(url):
    if not url:
        return False
    try:
        subprocess.run(["/usr/bin/open", url], capture_output=True, timeout=15)
        return True
    except Exception as exc:  # noqa: BLE001
        log("打开浏览器失败: %s" % exc)
        return False


def deliver(rec, extra_lines=(), open_page=True, push=True):
    """把结果送到 Notion、剪贴板、通知中心、默认浏览器和 stdout（Tuna 的结果区）。"""
    text = humanize(rec)
    page_url, note = push_to_notion(rec) if push else (None, None)
    copied = copy_to_clipboard(text)
    opened = open_in_browser(rec.get("url")) if open_page else False
    notify("《%s》(%s) %s" % (rec["title"], rec.get("year") or "?",
                             "已写入 Notion" if page_url else "已复制到剪贴板"))
    print(text)
    for line in extra_lines:
        print(line)
    if note:
        print("\n%s" % note)
    if page_url:
        print("🔗 %s" % page_url)
    if copied:
        print("✅ 已复制到剪贴板，需要手动粘贴时用得上。")
    else:
        print("⚠️ 剪贴板写入失败，请手动复制上面的内容。")
    if opened:
        print("🌐 已在默认浏览器打开豆瓣页面。")
    return text


# ---------------------------------------------------------------- 自动清理

MAX_DEBUG_LOG = 256 * 1024   # debug.log 超过这个大小就只留最后 400 行
MAX_HISTORY = 512 * 1024     # history.jsonl 同上，留最后 1000 行
KEEP_RECORDS_DAYS = 180      # 本地 records/ 保留天数（正式存档在 Notion，本地只是缓存）


def dir_usage(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def prune(force=False, verbose=False):
    """清掉会随时间长大的本地文件。每次跑完顺手做，不给用户添步骤。

    - debug.log / history.jsonl：按大小截断，保留尾部
    - records/*.json：超过 KEEP_RECORDS_DAYS 天没动过的删掉
      （Notion 里已经是正式存档，本地这份只是避免重复查豆瓣的缓存）
    - 系统临时目录里以 coof-movie- 开头的残留
    """
    cfg = load_config()
    days = cfg.get("keep_records_days", KEEP_RECORDS_DAYS)
    removed, trimmed = [], []

    def drop(path, reason):
        try:
            size = os.path.getsize(path)
            os.remove(path)
            removed.append((os.path.basename(path), size, reason))
        except OSError as exc:
            log("删不掉 %s: %s" % (path, exc))

    # 1) 按大小截断日志类文件
    for path, limit, keep in (
            (DEBUG_LOG, MAX_DEBUG_LOG, 400),
            (os.path.join(DATA_DIR, "history.jsonl"), MAX_HISTORY, 1000)):
        try:
            if os.path.exists(path) and os.path.getsize(path) > limit:
                before = os.path.getsize(path)
                with open(path, encoding="utf-8", errors="replace") as fh:
                    tail = fh.readlines()[-keep:]
                with open(path, "w", encoding="utf-8") as fh:
                    fh.writelines(tail)
                trimmed.append((os.path.basename(path), before - os.path.getsize(path), keep))
                log("已截断 %s（保留最后 %d 行）" % (os.path.basename(path), keep))
        except Exception as exc:  # noqa: BLE001
            log("截断 %s 失败: %s" % (path, exc))

    # 2) 过期的本地记录
    cutoff = time.time() - days * 86400
    if os.path.isdir(RECORDS_DIR):
        for name in os.listdir(RECORDS_DIR):
            if not name.endswith(".json"):
                continue
            path = os.path.join(RECORDS_DIR, name)
            try:
                if force or os.path.getmtime(path) < cutoff:
                    drop(path, "过期记录" if not force else "手动清空")
            except OSError:
                pass

    # 3) 系统临时目录里的残留（目前不会产生，留着以防万一）
    tmp = os.environ.get("TMPDIR") or "/tmp"
    try:
        for name in os.listdir(tmp):
            if name.startswith("coof-movie-"):
                drop(os.path.join(tmp, name), "临时文件")
    except OSError:
        pass

    if verbose:
        if trimmed:
            print("已截断：")
            for name, freed, keep in trimmed:
                print("   %-24s 释放 %6.1f KB（保留最后 %d 行）"
                      % (name, freed / 1024.0, keep))
        if removed:
            print("已删除：")
            for name, size, reason in removed:
                print("   %-24s %6.1f KB  (%s)" % (name, size / 1024.0, reason))
        if not trimmed and not removed:
            print("没有需要清理的东西。")
        print("\n当前占用：%.1f KB" % (dir_usage(DATA_DIR) / 1024.0))
    return removed


def save(rec):
    os.makedirs(RECORDS_DIR, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    rec["fetched_at"] = stamp
    path = os.path.join(RECORDS_DIR, "%s.json" % rec["douban_id"])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(DATA_DIR, "last.json"), "w", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(DATA_DIR, "history.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": stamp, "id": rec["douban_id"], "title": rec["title"]},
                            ensure_ascii=False) + "\n")
    return path


# ---------------------------------------------------------------- Notion

CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# 豆瓣字段 → Notion 属性名候选。按顺序匹配：先精确、再忽略大小写、最后包含。
# 候选取名从「更具体」到「更宽泛」，避免「评分」抢走「豆瓣评分」。
SYNONYMS = [
    ("title",          ["名称", "片名", "电影名", "电影", "标题", "title", "name"]),
    ("original_title", ["原名", "外文名", "original_title"]),
    ("directors",      ["导演", "director", "directors"]),
    ("actors",         ["主演", "演员", "cast", "actors"]),
    ("genres",         ["类型", "影片类型", "genre", "genres"]),
    ("countries",      ["制片国家/地区", "制片国家", "国家/地区", "国家", "地区", "country"]),
    ("languages",      ["语言", "language", "languages"]),
    ("pubdate",        ["上映日期", "上映时间", "上映", "发行日期", "release_date", "release"]),
    ("durations",      ["片长", "时长", "runtime", "duration"]),
    ("rating",         ["豆瓣评分", "评分", "rating", "分数"]),
    ("rating_count",   ["评价人数", "评分人数", "votes"]),
    ("year",           ["年份", "year"]),
    ("url",            ["豆瓣链接", "豆瓣条目", "豆瓣", "链接", "url", "link"]),
    ("poster",         ["海报", "封面", "poster", "cover"]),
    ("aka",            ["又名", "别名", "aka"]),
    ("intro",          ["简介", "剧情简介", "内容简介", "剧情", "intro", "summary"]),
]


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def save_config(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    os.chmod(CONFIG_PATH, 0o600)  # 里面有 token，锁一下权限
    return CONFIG_PATH


NOTION_HOST = "api.notion.com"
NOTION_DNS_CACHE = os.path.join(DATA_DIR, "dns-cache.json")
_NOTION_DNS_TTL = 300  # 秒
_notion_ips = {"at": 0.0, "ips": []}


def _dig_host_ips(host):
    """用 dig 直接查 A 记录。

    本机 mDNSResponder 解析 api.notion.com 冷查询时会卡满 30 秒（dig 只要几十毫秒），
    Tuna 里等不及就一直打转。所以绕开系统解析器自己查。
    """
    try:
        proc = subprocess.run(
            ["/usr/bin/dig", "+time=2", "+tries=1", "+short", host, "A"],
            capture_output=True, text=True, timeout=4)
    except Exception as exc:  # noqa: BLE001
        log("dig %s 失败: %s" % (host, exc))
        return []
    ips = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", line) and not line.startswith("0."):
            ips.append(line)
    return ips


def notion_host_ips(force=False):
    """返回 api.notion.com 的 IPv4 列表：dig 优先，失败退回上次缓存的 IP。"""
    now = time.time()
    if not force and _notion_ips["ips"] and now - _notion_ips["at"] < _NOTION_DNS_TTL:
        return _notion_ips["ips"]
    ips = _dig_host_ips(NOTION_HOST)
    if not ips:
        try:
            with open(NOTION_DNS_CACHE, encoding="utf-8") as fh:
                cached = json.load(fh)
            ips = [ip for ip in (cached.get("ips") or []) if isinstance(ip, str)]
            if ips:
                log("dig 没拿到结果，改用缓存的 IP：%s" % ips)
        except Exception:  # noqa: BLE001
            ips = []
    if ips:
        _notion_ips["at"] = now
        _notion_ips["ips"] = ips
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(NOTION_DNS_CACHE, "w", encoding="utf-8") as fh:
                json.dump({"host": NOTION_HOST, "at": now, "ips": ips}, fh)
        except Exception:  # noqa: BLE001
            pass
        log("解析 %s → %s" % (NOTION_HOST, ", ".join(ips)))
    return ips


def install_notion_dns_pin():
    """把 api.notion.com 固定到 dig 查到的 IP，避免 urllib 卡在系统 getaddrinfo 上。

    只替换这个主机名的解析结果；TLS 的 SNI 和证书校验仍按原主机名走。
    """
    if getattr(socket.getaddrinfo, "_coof_pinned", False):
        return
    orig = socket.getaddrinfo

    def pinned(host, port, family=0, type=0, proto=0, flags=0):
        if host == NOTION_HOST and family in (0, socket.AF_INET):
            ips = notion_host_ips()
            if ips:
                return [(socket.AF_INET, type or socket.SOCK_STREAM,
                         proto or socket.IPPROTO_TCP, "", (ip, port)) for ip in ips]
        return orig(host, port, family, type, proto, flags)

    pinned._coof_pinned = True
    socket.getaddrinfo = pinned


def notion_request(method, path, token, body=None, raw=None, ctype="application/json"):
    install_notion_dns_pin()
    url = NOTION_API + path
    if raw is not None:
        data = raw
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
    else:
        data = None
    last = None
    # 先直连（用上面固定好的 IP，不经过系统代理的 DNS），失败再走系统代理
    openers = [("直连", urllib.request.build_opener(urllib.request.ProxyHandler({}))),
               ("系统代理", urllib.request.build_opener())]
    # 网络层（TLS 断连之类）会偶发，重试几次；HTTP 4xx 是逻辑错误，直接返回
    for attempt in range(3):
        if attempt:
            time.sleep(2 * attempt)
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer %s" % token,
            "Notion-Version": NOTION_VERSION,
            "Content-Type": ctype,
        })
        for label, opener in openers:
            try:
                with opener.open(req, timeout=15) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                try:
                    detail = (json.loads(detail).get("message") or detail)[:300]
                except ValueError:
                    detail = detail[:300]
                log("Notion %s %s → HTTP %s: %s" % (method, path, exc.code, detail))
                return {"_error": "HTTP %s: %s" % (exc.code, detail)}
            except Exception as exc:  # noqa: BLE001
                last = exc
                log("Notion 请求失败（第 %d 次，%s）%s: %s" % (attempt + 1, label, path, exc))
    return {"_error": str(last)}


def notion_list_databases(token):
    data = notion_request("POST", "/search", token, {
        "filter": {"value": "database", "property": "object"}, "page_size": 50})
    out = []
    for r in data.get("results") or []:
        title = "".join(t.get("plain_text", "") for t in (r.get("title") or []))
        out.append({"id": r.get("id"), "title": title or "(无标题)", "url": r.get("url")})
    return out


def notion_get_database(token, db_id):
    return notion_request("GET", "/databases/%s" % db_id, token)


def match_property(props, names, used):
    for want in names:
        for key in props:
            if key not in used and key == want:
                return key
    for want in names:
        for key in props:
            if key not in used and key.lower() == want.lower():
                return key
    for want in names:
        for key in props:
            if key in used:
                continue
            if want.lower() in key.lower() or key.lower() in want.lower():
                return key
    return None


def first_date(values):
    for s in values or []:
        m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s or "")
        if m:
            return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.search(r"(\d{4})[-/.](\d{1,2})", s or "")
        if m:
            return "%04d-%02d-01" % (int(m.group(1)), int(m.group(2)))
    return None


def first_int(values):
    for s in values or []:
        m = re.search(r"(\d+)", str(s))
        if m:
            return int(m.group(1))
    return None


def rec_value(rec, key):
    v = rec.get(key)
    if key in ("directors", "actors", "genres", "countries", "languages",
               "pubdate", "durations", "aka"):
        return v or []
    return v


def to_property(ptype, value, key, ctx=None):
    """把豆瓣的值转成 Notion 属性 payload；类型对不上就返回 None 跳过。"""
    ctx = ctx or {}
    if value is None or value == "" or value == []:
        return None

    def as_text():
        return " / ".join(str(x) for x in value) if isinstance(value, list) else str(value)

    if ptype == "title":
        # 注意：link 必须嵌在 text 里，放外层会被 Notion 拒
        text_obj = {"content": as_text()[:1900]}
        link = ctx.get("title_link")
        if key == "name" and link:
            # 等价于在 Notion 里选中标题文字按 ⌘K 加链接
            text_obj["link"] = {"url": link}
        return {"title": [{"type": "text", "text": text_obj}]}
    if ptype == "rich_text":
        return {"rich_text": [{"text": {"content": as_text()[:1900]}}]}
    if ptype == "number":
        if key == "rating":
            try:
                return {"number": float(value)}
            except (TypeError, ValueError):
                return None
        n = first_int(value if isinstance(value, list) else [value])
        return {"number": n} if n is not None else None
    if ptype in ("select", "status"):
        return {ptype: {"name": as_text()[:100]}}
    if ptype == "multi_select":
        items = value if isinstance(value, list) else [value]
        return {"multi_select": [{"name": str(i)[:100]} for i in items if i]}
    if ptype == "date":
        d = first_date(value if isinstance(value, list) else [value])
        return {"date": {"start": d}} if d else None
    if ptype == "url":
        s = str(value)
        return {"url": s} if s.startswith("http") else None
    if ptype == "files":
        # 优先用已经上传到 Notion 的那份；外链在豆瓣防盗链下显示不出来
        upload_id = ctx.get("poster_upload")
        if upload_id:
            return {"files": [{"type": "file_upload", "name": "poster.jpg",
                               "file_upload": {"id": upload_id}}]}
        s = str(value)
        if s.startswith("http"):
            return {"files": [{"type": "external", "name": "poster",
                               "external": {"url": s}}]}
        return None
    if ptype == "checkbox":
        return {"checkbox": bool(value)}
    return None


# COOF2026 用的是一套自有的属性名（NAME / FILM / YEAR / time / Date / NUM /
# COUNTRY / KIND / POSTER / OTHER），跟豆瓣字段对不上，所以显式指定每个属性的角色。
# key = 属性名（小写），value = 角色。
PROPERTY_ROLES = {
    "name": "name", "名称": "name", "片名": "name", "title": "name", "电影": "name",
    "film": "film", "类别": "film", "媒介": "film",
    "year": "year", "年份": "year",
    "time": "duration", "片长": "duration", "时长": "duration", "runtime": "duration",
    "date": "watch_date", "观看日期": "watch_date", "观影日期": "watch_date", "日期": "watch_date",
    "num": "num", "序号": "num", "编号": "num",
    "country": "countries", "国家": "countries",
    "制片国家": "countries", "制片国家/地区": "countries",
    "kind": "genres", "类型": "genres", "genre": "genres",
    "poster": "poster", "海报": "poster", "封面": "poster",
    # OTHER 是你手写短评的地方，默认不碰；要填豆瓣简介得显式开 fill_other
    "other": "other", "备注": "other", "短评": "other", "简介": "other",
    "douban": "url", "豆瓣": "url", "豆瓣链接": "url", "链接": "url", "url": "url",
    "director": "directors", "导演": "directors",
    "actor": "actors", "主演": "actors", "演员": "actors",
    "language": "languages", "语言": "languages",
    "rating": "rating", "评分": "rating", "豆瓣评分": "rating",
    "aka": "aka", "又名": "aka", "别名": "aka",
}


def role_value(rec, role, ctx):
    """按角色取「写进 Notion 的最终值」。"""
    if role == "name":
        t = (rec.get("title") or "").strip()
        o = (rec.get("original_title") or "").strip()
        if o and o.lower() != t.lower() and o.lower() not in t.lower():
            return "%s %s" % (t, o)      # 「着魔 Possession」这种格式
        return t
    if role == "film":
        return "剧" if rec.get("is_tv") else "影"
    if role == "year":
        return rec.get("year") or None
    if role == "duration":
        n = first_int(rec.get("durations") or [])
        return str(n) if n else None
    if role == "watch_date":
        return ctx.get("today")
    if role == "num":
        return ctx.get("next_num")
    if role == "other":
        # 默认留空——那是写自己短评的地方，别自动灌一段豆瓣简介进去
        return (rec.get("intro") or "") if ctx.get("fill_other") else None
    if role == "skip":
        return None
    return rec_value(rec, role)


def build_properties(schema, rec, ctx):
    props = schema.get("properties") or {}
    payload, mapped, used = {}, [], set()

    # 1) 先按属性名显式认角色（COOF2026 走这条）
    for name, meta in props.items():
        role = PROPERTY_ROLES.get(name.strip().lower())
        if not role:
            continue
        used.add(name)
        value = role_value(rec, role, ctx)
        p = to_property(meta.get("type"), value, role, ctx)
        if p:
            payload[name] = p
            mapped.append("%s←%s" % (name, role))

    # 2) 没认出来的属性再按同义词猜，换个数据库也能用
    for key, names in SYNONYMS:
        if key in ("year", "durations", "pubdate", "watched_at", "title"):
            continue
        name = match_property(props, names, used)
        if not name:
            continue
        used.add(name)
        p = to_property(props[name].get("type"), rec_value(rec, key), key, ctx)
        if p:
            payload[name] = p
            mapped.append("%s←%s" % (name, key))
    return payload, mapped


def download_poster(url):
    """下载豆瓣海报。豆瓣图床有防盗链，必须带 Referer 才给图。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": DESKTOP_UA,
        "Referer": "https://movie.douban.com/",
        "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read(), (resp.headers.get("Content-Type") or "image/jpeg")


def notion_upload_poster(token, url):
    """把海报下载后上传到 Notion，返回 file_upload id（失败返回 None）。

    豆瓣图片是外链直接给 Notion 会显示不出来（防盗链），必须走这一步。
    """
    try:
        data, ctype = download_poster(url)
    except Exception as exc:  # noqa: BLE001
        log("下载海报失败: %s" % exc)
        return None
    if not data:
        return None
    ext = "png" if "png" in ctype else "jpg"
    up = notion_request("POST", "/file_uploads", token,
                        {"filename": "poster.%s" % ext, "content_type": ctype})
    if up.get("_error") or not up.get("id"):
        log("创建上传失败: %s" % up)
        return None
    boundary = "----coofmovieboundary"
    body = b"".join([
        ("--%s\r\n" % boundary).encode(),
        ('Content-Disposition: form-data; name="file"; filename="poster.%s"\r\n' % ext).encode(),
        ("Content-Type: %s\r\n\r\n" % ctype).encode(),
        data, b"\r\n",
        ("--%s--\r\n" % boundary).encode(),
    ])
    sent = notion_request("POST", "/file_uploads/%s/send" % up["id"], token, raw=body,
                          ctype="multipart/form-data; boundary=%s" % boundary)
    if sent.get("_error") or sent.get("status") != "uploaded":
        log("上传海报失败: %s" % sent)
        return None
    log("海报已上传 (%d 字节, %s)" % (len(data), ctype))
    return up["id"]


def notion_next_number(token, db_id, prop_name):
    """NUM 这类递增序号：查当前最大值 +1。"""
    data = notion_request("POST", "/databases/%s/query" % db_id, token, {
        "sorts": [{"property": prop_name, "direction": "descending"}], "page_size": 5})
    nums = []
    for r in data.get("results") or []:
        v = (r.get("properties") or {}).get(prop_name) or {}
        if isinstance(v.get("number"), (int, float)):
            nums.append(int(v["number"]))
    return max(nums) + 1 if nums else 1


def resolve_database(token, cfg):
    """确定用哪个数据库；没配就自动找，找到唯一一个就记住。"""
    db_id = cfg.get("notion_database_id")
    if db_id:
        return db_id, None
    dbs = notion_list_databases(token)
    if not dbs:
        return None, ("⚠️ Notion 里找不到任何数据库。请确认已把 COOF2026 页面"
                      "「连接」给这个集成（页面右上角 ••• → 连接）。")
    if len(dbs) > 1:
        listing = "\n".join("    %s   %s" % (d["title"], d["id"]) for d in dbs)
        return None, ("⚠️ 找到多个数据库，无法确定用哪个。把要用的那个 id 写进 %s 的 "
                      "notion_database_id：\n%s" % (CONFIG_PATH, listing))
    cfg["notion_database_id"] = dbs[0]["id"]
    save_config(cfg)
    log("自动锁定数据库 %s（%s）" % (dbs[0]["id"], dbs[0]["title"]))
    return dbs[0]["id"], None


def notion_find_existing(token, db_id, rec):
    """按豆瓣链接查 COOF2026 里已有的同一条，防止重跑时建出两条。"""
    target = (rec.get("url") or "").strip().rstrip("/")
    title = (rec.get("title") or "").strip()
    if not target and not title:
        return None
    body = {"page_size": 10}
    if title:
        # Notion 不能按超链接过滤，先用片名缩小范围，再逐条比对 href
        body["filter"] = {"property": "NAME", "title": {"contains": title[:50]}}
    data = notion_request("POST", "/databases/%s/query" % db_id, token, body)
    if data.get("_error"):
        return None
    for row in data.get("results") or []:
        items = ((row.get("properties") or {}).get("NAME") or {}).get("title") or []
        for item in items:
            href = (item.get("href") or "").strip().rstrip("/")
            if target and href == target:
                return row.get("url")
    return None


class _NotionDeadline(BaseException):
    """继承 BaseException：别被各处的 except Exception 吞掉，必须一路抛到超时兜底那里。"""


def _on_notion_deadline(signum, frame):
    raise _NotionDeadline()


def push_to_notion(rec):
    """往 COOF2026 数据库建一条新页面。返回 (页面URL, 说明文字)。

    外面套 45 秒硬超时：Notion 卡住时放弃写入，至少把本地结果还给 Tuna，
    不能让 Tuna 一直转圈最后被掐掉、什么都没留下来。
    """
    cfg = load_config()
    token = cfg.get("notion_token")
    if not token:
        return None, None  # 没配就静默跳过
    old_handler = signal.signal(signal.SIGALRM, _on_notion_deadline)
    signal.setitimer(signal.ITIMER_REAL, 45)
    try:
        return _push_to_notion(rec, cfg, token)
    except _NotionDeadline:
        log("写 Notion 超过 45 秒，已放弃（本地记录仍已输出）")
        return None, "⚠️ 写 Notion 超时（超过 45 秒），这次没有写进去；稍后再跑一次即可（结果已复制到剪贴板）。"
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)


def _push_to_notion(rec, cfg, token):
    db_id, err = resolve_database(token, cfg)
    if err:
        return None, err

    schema = notion_get_database(token, db_id)
    if schema.get("_error"):
        return None, "⚠️ 读 Notion 数据库失败：%s" % schema["_error"]

    existing = notion_find_existing(token, db_id, rec)
    if existing:
        log("Notion 已有同一条，跳过新建：%s" % existing)
        return existing, "ℹ️ 这条已经在 Notion COOF2026 里了（同一豆瓣链接），没有重复新建。"

    opts = cfg.get("options") or {}
    ctx = {
        "today": datetime.now().strftime("%Y-%m-%d"),
        # OTHER 默认不填——那是你写自己短评的地方
        "fill_other": bool(opts.get("fill_other", False)),
        # 片名做成指向豆瓣的超链接，默认开
        "title_link": (rec.get("url") or None) if opts.get("title_link", True) else None,
    }
    for name, meta in (schema.get("properties") or {}).items():
        role = PROPERTY_ROLES.get(name.strip().lower())
        # 序号类属性（NUM）需要先问数据库当前最大值
        if role == "num" and meta.get("type") == "number":
            ctx["next_num"] = notion_next_number(token, db_id, name)
        # 海报要先把图片下载再上传到 Notion，外链在豆瓣防盗链下不显示
        elif role == "poster" and meta.get("type") == "files" and rec.get("poster"):
            ctx["poster_upload"] = notion_upload_poster(token, rec["poster"])

    payload, mapped = build_properties(schema, rec, ctx)
    if not payload:
        return None, "⚠️ 数据库里没有匹配得上的属性，没有写入。"

    log("正在写 Notion 页面…")
    page = notion_request("POST", "/pages", token,
                          {"parent": {"database_id": db_id}, "properties": payload})
    if page.get("_error"):
        return None, "⚠️ 建页面失败：%s" % page["_error"]
    log("Notion 已写入，映射：%s" % ", ".join(mapped))
    return page.get("url"), "📝 已在 Notion COOF2026 里新建页面（映射 %d 个字段）" % len(payload)


# ---------------------------------------------------------------- 补标题链接


def name_queries(name):
    """从「中文名 外文名」里拆出几个可搜索的关键词，按优先级排。"""
    cjk = "".join(re.findall(r"[一-鿿·]+", name)).strip("· ")
    latin = re.sub(r"[一-鿿·]+", " ", name).strip()
    out = []
    for q in (cjk, name.strip(), latin):
        if q and q not in out:
            out.append(q)
    return out


def resolve_link(name, year, attempts=3):
    """拿片名去豆瓣找条目。返回 (url, 标题, 年份, 是否高置信)。

    一个都没搜到通常不是「这片子不存在」，而是豆瓣短时频控——
    所以这里会等一会儿重试，而不是直接放弃。
    """
    best = None
    for attempt in range(attempts):
        if attempt:
            wait = 20 * attempt
            log("没搜到任何结果，可能是频控，等 %d 秒重试" % wait)
            time.sleep(wait)
        best = None
        for q in name_queries(name):
            ranked = rank(search_suggest(q), q, year)
            if not ranked:
                continue
            top = ranked[0]
            year_ok = (not year) or top.get("year") == str(year)
            margin = top["_score"] - (ranked[1]["_score"] if len(ranked) > 1 else 0)
            conf = top["_score"] >= 100 and year_ok and margin >= 30
            if best is None or top["_score"] > best[0]:
                best = (top["_score"], top, conf)
            if conf:
                break
        if best:
            break
    if not best:
        return None
    _, c, conf = best
    return ("https://movie.douban.com/subject/%s/" % c["id"],
            c["title"], c.get("year"), conf)


def fetch_all_pages(token, db_id):
    """把整个库的条目都取回来（自动翻页）。"""
    out, cursor = [], None
    while True:
        body = {"page_size": 100, "sorts": [{"timestamp": "created_time", "direction": "ascending"}]}
        if cursor:
            body["start_cursor"] = cursor
        r = notion_request("POST", "/databases/%s/query" % db_id, token, body)
        if r.get("_error"):
            log("查询失败: %s" % r["_error"])
            break
        out.extend(r.get("results") or [])
        if not r.get("has_more"):
            break
        cursor = r.get("next_cursor")
    return out


def plain(rich):
    return "".join(x.get("plain_text", "") for x in (rich or []))


def title_link_of(page, title_name):
    rich = (page.get("properties") or {}).get(title_name, {}).get("title") or []
    if not rich:
        return None, ""
    return ((rich[0].get("text") or {}).get("link") or {}).get("url"), plain(rich)


def link_titles(spec=None, dry_run=False, limit=25):
    """给已有的条目补上「片名 → 豆瓣」的超链接。"""
    cfg = load_config()
    token = cfg.get("notion_token")
    if not token:
        print("还没配 Notion token。")
        return 1
    db_id, err = resolve_database(token, cfg)
    if err:
        print(err)
        return 1
    schema = notion_get_database(token, db_id)
    if schema.get("_error"):
        print("读数据库失败：%s" % schema["_error"])
        return 1
    props = schema.get("properties") or {}
    title_name = next((k for k, v in props.items() if v.get("type") == "title"), None)
    num_name = next((k for k, v in props.items()
                     if PROPERTY_ROLES.get(k.strip().lower()) == "num"), None)
    if not title_name:
        print("这个数据库里没有标题属性。")
        return 1

    lo = hi = None
    if spec:
        m = re.match(r"^\s*(\d+)\s*(?:[-~到]\s*(\d+))?\s*$", spec)
        if not m:
            print("范围写法：148-155，或者单个数字。")
            return 1
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo

    pages = fetch_all_pages(token, db_id)
    todo = []
    for p in pages:
        n = ((p.get("properties") or {}).get(num_name, {}) or {}).get("number") if num_name else None
        if lo is not None and (not isinstance(n, int) or n < lo or n > hi):
            continue
        link, text = title_link_of(p, title_name)
        if link or not text:
            continue
        year = plain(((p.get("properties") or {}).get("YEAR", {}) or {}).get("rich_text"))
        todo.append((n, p["id"], text, year))
    todo.sort(key=lambda x: -(x[0] or 0))

    if not todo:
        print("没有需要补链接的条目。")
        return 0
    if len(todo) > limit:
        print("要补 %d 条，这次先做最新的 %d 条（豆瓣有频控，别一次打太多）。\n"
              % (len(todo), limit))
        todo = todo[:limit]

    print("准备给 %d 条补标题链接%s\n" % (len(todo), "（试运行，不写入）" if dry_run else ""))
    done = unsure = failed = 0
    for n, pid, text, year in todo:
        got = resolve_link(text, year)
        if not got:
            print("  NUM %-5s %-34s ⚠️ 豆瓣没搜到" % (n, text[:34]))
            failed += 1
            continue
        url, mtitle, myear, conf = got
        if not conf:
            print("  NUM %-5s %-34s ⚠️ 不确定，跳过（豆瓣最接近：%s %s）"
                  % (n, text[:34], mtitle, myear))
            unsure += 1
            continue
        if dry_run:
            print("  NUM %-5s %-34s → %s" % (n, text[:34], url))
            done += 1
            continue
        r = notion_request("PATCH", "/pages/%s" % pid, token,
                           {"properties": {title_name: {"title": [
                               {"type": "text", "text": {"content": text, "link": {"url": url}}}]}}})
        if r.get("_error"):
            print("  NUM %-5s %-34s ❌ 写入失败：%s" % (n, text[:34], r["_error"][:60]))
            failed += 1
        else:
            print("  NUM %-5s %-34s ✅ → %s %s" % (n, text[:34], mtitle, myear or ""))
            done += 1

    print("\n完成：%d 条已补，%d 条不确定跳过，%d 条没搜到。" % (done, unsure, failed))
    if unsure or failed:
        print("上面标 ⚠️ 的可以手动补，或告诉我，我按你给的正确条目来写。")
    return 0


# ---------------------------------------------------------------- 主流程


def parse_input(text):
    """从模糊输入里拆出 (片名, 年份, 直接指定的 id)。"""
    text = text.strip()
    m = re.search(r"(?:subject/|id:)?(\d{5,})", text)
    if m and ("douban.com" in text or text.startswith("id:") or text.isdigit()):
        return None, None, m.group(1)
    year = None
    ym = re.search(r"(19|20)\d{2}", text)
    if ym:
        year = ym.group(0)
        text = (text[:ym.start()] + " " + text[ym.end():]).strip()
    title = re.sub(r"[\s·・,，、\-—|/]+", " ", text).strip()
    return title, year, None


SELF = "~/Library/Scripts/coof-movie.py"

NOTION_HELP = """Notion 相关命令：

  %s --set-notion-token <token>   保存集成 token（只会存在本机，权限 600）
  %s --notion-dbs                 列出集成能访问的数据库
  %s --notion-schema              打印 COOF2026 的属性名和类型
  %s --set-notion-db <id或URL>    手动指定数据库
  %s --no-notion <片名>           这次只查豆瓣，不写 Notion""" % ((SELF,) * 5)


def handle_command(argv):
    """处理 --notion-* 这类管理命令。返回 True 表示已经处理完，不用再查豆瓣。"""
    cmd = argv[0]
    if cmd == "--notion-help":
        print(NOTION_HELP)
        return True

    if cmd == "--prune":
        prune(force="--all" in argv, verbose=True)
        return True

    if cmd == "--link-titles":
        rng = next((a for a in argv[1:] if not a.startswith("--")), None)
        link_titles(rng, dry_run="--dry-run" in argv)
        # 注意要返回 True：返回 0 会被上层当成「没处理」，又拿参数去当片名搜一遍
        return True

    if cmd == "--stats":
        print("数据目录：%s" % DATA_DIR)
        print("总占用：%.1f KB\n" % (dir_usage(DATA_DIR) / 1024.0))
        for label, path in (("本地记录 records/", RECORDS_DIR),
                            ("查询历史 history.jsonl", os.path.join(DATA_DIR, "history.jsonl")),
                            ("调试日志 debug.log", DEBUG_LOG)):
            if os.path.isdir(path):
                print("  %-26s %4d 个文件  %7.1f KB"
                      % (label, len(os.listdir(path)), dir_usage(path) / 1024.0))
            elif os.path.exists(path):
                print("  %-26s %19.1f KB" % (label, os.path.getsize(path) / 1024.0))
            else:
                print("  %-26s %s" % (label, "(无)"))
        print("\n海报只在内存里过一遍，不落盘，所以不占空间。")
        return True

    if cmd == "--set-notion-token":
        if len(argv) < 2:
            print("用法：%s --set-notion-token <token>" % SELF)
            return True
        cfg = load_config()
        cfg["notion_token"] = argv[1].strip()
        cfg.pop("notion_database_id", None)  # token 换了，数据库重新自动识别
        print("✅ token 已保存到 %s（权限 600）" % save_config(cfg))
        return True

    if cmd == "--set-notion-db":
        if len(argv) < 2:
            print("用法：%s --set-notion-db <数据库名 或 ID 或 URL>" % SELF)
            return True
        arg = argv[1].strip()
        raw = arg.split("?")[0].rstrip("/").split("/")[-1].replace("-", "")
        m = re.search(r"([0-9a-fA-F]{32})", raw)
        cfg = load_config()
        token = cfg.get("notion_token")
        if m:
            s = m.group(1).lower()
            db_id = "%s-%s-%s-%s-%s" % (s[0:8], s[8:12], s[12:16], s[16:20], s[20:32])
            title = db_id
        elif token:
            # 按名字找（支持部分匹配，多条命中就列出来让你选）
            dbs = [d for d in notion_list_databases(token)
                   if arg.lower() in (d["title"] or "").lower()]
            if not dbs:
                print("找不到名字里含「%s」的数据库。可用：%s"
                      % (arg, "、".join(d["title"] for d in notion_list_databases(token))))
                return True
            if len(dbs) > 1:
                print("「%s」匹配到多个，把名字写全一点：\n%s"
                      % (arg, "\n".join("   %s" % d["title"] for d in dbs)))
                return True
            db_id, title = dbs[0]["id"], dbs[0]["title"]
        else:
            print("还没配 token，认不出这个名字。")
            return True
        cfg["notion_database_id"] = db_id
        save_config(cfg)
        print("✅ 之后都会记录到：%s" % title)
        return True

    if cmd == "--option":
        if len(argv) < 2:
            cfg = load_config()
            print("当前选项：%s" % json.dumps(cfg.get("options") or {}, ensure_ascii=False))
            print("\n用法：%s --option fill_other=on" % SELF)
            print("      fill_other   把豆瓣简介写进 OTHER（默认 off）")
            print("      title_link   片名做成豆瓣超链接（默认 on）")
            return True
        cfg = load_config()
        opts = cfg.get("options") or {}
        for pair in argv[1:]:
            if "=" not in pair:
                continue
            k, v = pair.split("=", 1)
            opts[k.strip()] = v.strip().lower() in ("1", "on", "true", "yes", "开")
        cfg["options"] = opts
        save_config(cfg)
        print("✅ 选项已更新：%s" % json.dumps(opts, ensure_ascii=False))
        return True

    if cmd in ("--notion-dbs", "--notion-schema"):
        cfg = load_config()
        token = cfg.get("notion_token")
        if not token:
            print("还没配 token。\n")
            print(NOTION_HELP)
            return True
        if cmd == "--notion-dbs":
            dbs = notion_list_databases(token)
            if not dbs:
                print("这个集成看不到任何数据库。\n"
                      "请到 COOF2026 页面右上角 ••• → 连接，把这个集成加进去。")
            for d in dbs:
                print("%s\n    id:  %s\n    url: %s" % (d["title"], d["id"], d["url"]))
            return True
        db_id, err = resolve_database(token, cfg)
        if err:
            print(err)
            return True
        schema = notion_get_database(token, db_id)
        if schema.get("_error"):
            print("读数据库失败：%s" % schema["_error"])
            return True
        title = "".join(t.get("plain_text", "") for t in (schema.get("title") or []))
        print("数据库：%s\nid: %s\n" % (title or "(无标题)", db_id))
        print("%-26s %s" % ("属性名", "类型"))
        print("-" * 40)
        for name, meta in (schema.get("properties") or {}).items():
            print("%-26s %s" % (name, meta.get("type")))
        return True

    return False


def main(argv):
    log("---- 启动 ----")
    log("argv=%r" % (argv,))
    log("cwd=%s uid=%s" % (os.getcwd(), os.getuid()))
    log("stdin_tty=%s stdout_tty=%s" % (sys.stdin.isatty(), sys.stdout.isatty()))
    log("PATH=%s" % os.environ.get("PATH", ""))
    if argv and argv[0].startswith("--") and handle_command(argv):
        return 0

    # 每次跑都顺手清一遍，不给用户添步骤
    try:
        prune()
    except Exception as exc:  # noqa: BLE001 - 清理失败绝不能影响主流程
        log("自动清理出错（已忽略）: %s" % exc)

    args = [a for a in argv if not a.startswith("--")]
    flags = set(a for a in argv if a.startswith("--"))
    open_page = "--no-open" not in flags
    push = "--no-notion" not in flags
    raw = " ".join(args).strip()
    if not raw and not sys.stdin.isatty():
        # Tuna 按 @tuna.input arguments 走 argv；这里兜住万一它走的是 stdin 的情况。
        # 带超时，避免 stdin 是个一直不关闭的管道而卡死。
        try:
            import select
            ready, _, _ = select.select([sys.stdin], [], [], 0.4)
            if ready:
                raw = (sys.stdin.read() or "").strip()
                log("从 stdin 读到输入")
        except Exception as exc:  # noqa: BLE001
            log("读 stdin 失败: %s" % exc)
    log("解析后 raw=%r" % raw)
    if not raw:
        if "--ask" in flags:
            raw = ask_text() or ""
            if not raw:
                print("已取消。")
                return 0
        else:
            # 兜底：直接回车运行（没走 Run with Input）时，用剪贴板里的片名。
            # 只在剪贴板是一行短文本时才认，避免把整篇文章当成片名。
            raw = clipboard_text()
            if raw:
                log("没有参数，改用剪贴板内容: %r" % raw)
                print("（没有带输入，使用剪贴板内容：%s）\n" % raw)
            else:
                print(USAGE)
                return 0

    title, year, forced_id = parse_input(raw)
    log("输入=%r → 片名=%r 年份=%r id=%r" % (raw, title, year, forced_id))

    if forced_id:
        rec = fetch_detail(forced_id)
        if not rec:
            print("抓不到豆瓣条目 %s。" % forced_id)
            return 1
        path = save(rec)
        deliver(rec, ["本地记录：%s" % path], open_page=open_page, push=push)
        return 0

    # 先看缓存，避免重复请求
    if "--refresh" not in flags:
        for cid, path in _cache_lookup(title, year):
            try:
                with open(path, encoding="utf-8") as fh:
                    rec = json.load(fh)
                log("命中缓存 %s" % path)
                print("⚠️ 这部你之前已经查过了（%s），下面存的是当时抓到的数据。"
                      % (rec.get("fetched_at") or "时间未知"))
                print("   要重新抓一遍：再跑一次时带上 --refresh\n")
                deliver(rec, ["本地记录：%s" % path], open_page=open_page, push=push)
                return 0
            except Exception:  # noqa: BLE001
                continue

    candidates = search_suggest(title)
    if not candidates and title != raw:
        candidates = search_suggest(raw)
    if not candidates:
        time.sleep(6)  # 可能是频控，等一会儿再试一次
        candidates = search_suggest(title)
    if not candidates:
        candidates = search_rexxar(title)

    if not candidates:
        print("没搜到《%s》。\n"
              "可能是片名不对，也可能刚好撞上豆瓣的短时频控（通常等 1-2 分钟再试就好）。" % raw)
        return 1

    ranked = rank(candidates, title, year)
    top = ranked[0]
    confident = top["_score"] >= 100 and (len(ranked) < 2 or top["_score"] - ranked[1]["_score"] >= 30)

    no_picker = "--no-picker" in flags or os.environ.get("COOF_NO_PICKER") == "1"
    if confident or no_picker:
        chosen = top
        if not confident:
            log("分数接近，自动取最高分：%s" % top["title"])
    elif "--picker" in flags:
        chosen = pick(ranked)
        if chosen is None:
            print("已取消。")
            return 0
    else:
        # 默认走非阻塞路径：列出候选让人带年份重跑，绝不弹模态框
        log("分数接近，列出候选（非阻塞）")
        text = candidates_text(ranked, raw)
        copy_to_clipboard(text)
        notify("《%s》匹配到多部，需要更精确的片名" % raw)
        print(text)
        print("\n✅ 候选已复制到剪贴板。")
        return 0

    rec = fetch_detail(chosen["id"])
    if not rec:
        print("匹配到《%s》但抓详情失败，稍后再试。" % chosen["title"])
        return 1

    path = save(rec)
    extra = []
    if len(ranked) > 1:
        extra.append("候选还有：%s" % "、".join(
            "%s(%s)" % (c["title"], c.get("year") or "?") for c in ranked[1:4]))
    extra.append("本地记录：%s" % path)
    deliver(rec, extra, open_page=open_page, push=push)
    return 0


def _cache_lookup(title, year):
    """在 history/records 里找同名同年的记录。"""
    if not os.path.isdir(RECORDS_DIR):
        return []
    hits = []
    for name in os.listdir(RECORDS_DIR):
        if not name.endswith(".json"):
            continue
        path = os.path.join(RECORDS_DIR, name)
        try:
            with open(path, encoding="utf-8") as fh:
                rec = json.load(fh)
        except Exception:  # noqa: BLE001
            continue
        if rec.get("title") != title:
            continue
        if year and rec.get("year") != str(year):
            continue
        hits.append((name, path))
    return hits


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        log("被中断")
        sys.exit(130)
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        # 关键：异常绝不能只在 stderr 里烂掉，否则 Tuna 那边就是「什么都没发生」
        import traceback
        tb = traceback.format_exc()
        log("崩溃:\n%s" % tb)
        print("❌ 脚本出错了，把下面这段发给我：\n")
        print(tb[-1500:])
        sys.exit(1)
