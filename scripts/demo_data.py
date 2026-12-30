"""Demo data for screenshots and trying the panel out: two sprints around today, tickets, hours,
a work item, two 執行狀態, an AI suggestion and a review, all made by sprint's own code (tickets go through
what a Jira sync uses, the rest through the panel's actions). Every name and text is made up;
the site is example.atlassian.net. Nothing reaches Jira.

    /usr/bin/python3 -I scripts/demo_data.py <new folder>
    CUBI_SPRINT_DIR=<that folder> /usr/bin/python3 serve.py
"""
import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import sprint  # noqa: E402 — first: the modules import each other in this order
from common import apply_issue  # noqa: E402
from jira import parse_issue  # noqa: E402
from store import Store  # noqa: E402

POINTS = "customfield_10016"
STATUS = {"done": ("完成", "done"), "doing": ("進行中", "indeterminate"), "todo": ("待辦", "new")}
# key, summary, status, points
CURRENT = [("PROJ-101", "登入頁加上「記住我」", "done", 3), ("PROJ-102", "密碼重設信的連結過期處理", "doing", 2),
           ("PROJ-103", "帳號設定頁改版", "doing", 5), ("PROJ-104", "登入失敗次數上限", "todo", 1),
           ("PROJ-105", "第三方登入按鈕", "todo", None), ("PROJ-106", "登入流程的錯誤訊息統一", "done", 2)]
PREVIOUS = [("PROJ-90", "首頁載入速度改善", "done", 3), ("PROJ-91", "通知中心未讀數", "done", 2), ("PROJ-92", "搜尋結果分頁", "done", 5)]


def act(folder, action, payload):
    """One panel action, as sprint.py runs it: its own store, saved after."""
    store = Store(folder)
    try:
        out = sprint.ACTIONS[action](store, payload)
        store.save()
        return out
    finally:
        store.close()


def tickets(folder, label, rows, resolved):
    store = Store(folder)
    try:
        for key, summary, state, points in rows:
            name, category = STATUS[state]
            fields = {"summary": summary, "status": {"name": name, "statusCategory": {"key": category}},
                      "resolutiondate": resolved if state == "done" else None, POINTS: points}
            apply_issue(store, parse_issue({"key": key, "fields": fields}, POINTS))
            store.add_to_sprint(label, key)
        store.save()
    finally:
        store.close()


def main(folder):
    if os.path.exists(folder) and os.listdir(folder):
        sys.exit(f"{folder} 不是空的：示範資料只寫進新的資料夾")
    today = date.today()
    start = today - timedelta(days=today.weekday() + (7 if today.weekday() < 3 else 0))   # a few days in
    prev = start - timedelta(days=14)
    act(folder, "config.set", {"site": "example.atlassian.net", "projectKey": "PROJ", "pointsField": POINTS, "hoursPerPoint": 8})
    act(folder, "sprint.new", {"label": "Sprint09", "name": "Sprint 9", "start": prev.isoformat(), "end": (start - timedelta(days=1)).isoformat()})
    act(folder, "sprint.new", {"label": "Sprint10", "name": "Sprint 10", "start": start.isoformat(),
                               "end": (start + timedelta(days=13)).isoformat(), "goal": "登入流程改版"})
    tickets(folder, "Sprint09", PREVIOUS, (start - timedelta(days=3)).isoformat())
    tickets(folder, "Sprint10", CURRENT, (start + timedelta(days=1)).isoformat())
    act(folder, "sprint.select", {"label": "Sprint10"})
    at = lambda day, hour: datetime.combine(start + timedelta(days=day), datetime.min.time()).replace(hour=hour).isoformat(timespec="minutes")  # noqa: E731
    for key, day, hour, minutes, kind, note in [("PROJ-101", 0, 10, 180, "開發", ""), ("PROJ-101", 1, 14, 90, "討論", "跟設計對畫面"),
                                                ("PROJ-102", 1, 10, 150, "開發", ""), ("PROJ-103", 2, 10, 240, "開發", ""),
                                                ("PROJ-106", 0, 15, 120, "開發", ""), ("PROJ-103", 2, 15, 60, "會議", "需求確認")]:
        if start + timedelta(days=day) <= today:
            act(folder, "time.add", {"key": key, "start": at(day, hour), "minutes": minutes, "kind": kind, "note": note})
    act(folder, "time.add", {"item": "內部工具維護", "newItem": True, "itemCounted": True, "start": at(0, 9), "minutes": 45, "kind": "其他", "note": "整理部署腳本"})
    # 執行狀態: one with a line, one without; the other tickets have none
    act(folder, "ticket.progress", {"key": "PROJ-103", "state": "等確認", "note": "版面等設計回覆，先做資料那一半"})
    act(folder, "ticket.progress", {"key": "PROJ-102", "state": "code review"})
    store = Store(folder)   # as estimate.brief leaves it: a session was asked
    store.ticket("PROJ-105")["suggestion"] = {"pending": True, "asked": datetime.now().timestamp()}
    store.save()
    store.close()
    act(folder, "estimate.suggest", {"key": "PROJ-105", "points": 3, "confidence": "中", "reason": "要接兩家登入服務，畫面與錯誤處理可以沿用 PROJ-106。"})
    act(folder, "review.update", {"label": "Sprint10", "summary": "登入相關的兩張單準時完成，帳號設定頁比預期花時間。排進來的點數超過容量，下一期要少排一些。",
                                  "wentWell": ["小單拆得夠細，做完就能驗", "錯誤訊息統一一次到位"], "toImprove": ["排的點數超過容量", "需求確認的會議偏多"],
                                  "suggestions": ["規劃時先對容量再排單", "需求確認集中在週一"], "thanks": [{"who": "示範夥伴", "why": "幫忙看登入流程的畫面"}]})
    print(f"示範資料寫好了：{folder}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("用法：/usr/bin/python3 -I scripts/demo_data.py <新的資料夾>")
    main(os.path.abspath(sys.argv[1]))
