#!/usr/bin/python3
# -*- coding: utf-8 -*-
# @tuna.name 记录到哪个页面
# @tuna.subtitle 切换「记录电影」写入的 Notion 数据库
# @tuna.icon symbol:arrow.triangle.2.circlepath
# @tuna.mode inline
# @tuna.input arguments
# @tuna.output text
#
# 换一次就记住，之后「记录电影」都写进这个页面，不用每次再选。
#
# 用法：
#   直接运行          → 显示当前目标 + 可选的数据库清单
#   把名字当输入传进来  → 切换（支持部分匹配，如 "COOF"）
#   复制名字后直接运行  → 同样会切换（读剪贴板）

import importlib.util
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MAIN_SCRIPT = os.path.join(SCRIPT_DIR, "coof-movie.py")


def load_main():
    spec = importlib.util.spec_from_file_location("coofmovie", MAIN_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def match(dbs, query):
    q = query.strip().lower()
    if not q:
        return []
    exact = [d for d in dbs if (d["title"] or "").lower() == q]
    if exact:
        return exact
    return [d for d in dbs if q in (d["title"] or "").lower()]


def show(cm, dbs, cur_id, note=None):
    if note:
        print(note + "\n")
    cur = next((d for d in dbs if d["id"] == cur_id), None)
    print("当前记录到：%s" % (cur["title"] if cur else "(未知，可能已被移出连接)"))
    print("\n可选的页面：")
    for d in dbs:
        mark = "  ← 当前" if d["id"] == cur_id else ""
        print("   %s%s" % (d["title"], mark))
    print("\n换一个：把名字当输入传进来（支持部分匹配，例如 COOF），"
          "或者先复制名字再直接运行本命令。")
    return 0


def main(argv):
    cm = load_main()
    args = [a for a in argv if not a.startswith("--")]
    query = " ".join(args).strip()

    cfg = cm.load_config()
    token = cfg.get("notion_token")
    if not token:
        print("还没配 Notion。先跑：\n  %s --set-notion-token <token>" % MAIN_SCRIPT)
        return 0

    dbs = cm.notion_list_databases(token)
    if not dbs:
        print("这个 Notion 连接看不到任何数据库。\n"
              "请到目标页面右上角 ••• → 连接，把它加进去。")
        return 0

    cur_id = cfg.get("notion_database_id")

    # 没有显式输入时，看剪贴板里是不是某个页面名（复制名字→直接运行 的用法）
    from_clipboard = False
    if not query:
        clip = cm.clipboard_text()
        if clip and match(dbs, clip):
            query, from_clipboard = clip, True

    if not query:
        return show(cm, dbs, cur_id)

    hits = match(dbs, query)
    if not hits:
        return show(cm, dbs, cur_id,
                    "没找到名字里含「%s」的页面。" % query)
    if len(hits) > 1:
        return show(cm, dbs, cur_id,
                    "「%s」匹配到多个，把名字写全一点：" % query)

    target = hits[0]
    cfg["notion_database_id"] = target["id"]
    cm.save_config(cfg)

    src = "（来自剪贴板）" if from_clipboard else ""
    print("✅ 已切换%s：之后「记录电影」都会写进「%s」。" % (src, target["title"]))
    print("\n想换回去：再跑一次本命令，输入 COOF2026")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
