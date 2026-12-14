"""Jira Cloud REST, with the account from ~/.config/atlassian/netrc (machine <site>)."""
import base64
import json
import netrc
import os
import re
import urllib.error
import urllib.parse
import urllib.request


class JiraError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class Jira:
    def __init__(self, site, netrc_path, timeout=15):
        self.site = site
        self.netrc_path = os.path.expanduser(netrc_path)
        self.timeout = timeout

    def _auth(self):
        try:
            login, _, password = netrc.netrc(self.netrc_path).authenticators(self.site) or (None, None, None)
        except (FileNotFoundError, netrc.NetrcParseError) as e:
            raise JiraError(f"讀不到 {self.netrc_path}：{e}")
        if not login or not password:
            raise JiraError(f"{self.netrc_path} 沒有 {self.site} 的帳密")
        return "Basic " + base64.b64encode(f"{login}:{password}".encode()).decode()

    def api(self, method, path, body=None, query=None):
        url = f"https://{self.site}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": self._auth(), "Accept": "application/json",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            if e.code in (401, 403):
                raise JiraError("Jira 認證失敗（401/403），檢查 netrc 的帳號與 token", e.code)
            raise JiraError(f"{method} {path} → HTTP {e.code} {detail}", e.code)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise JiraError(f"連不上 Jira：{e}")
        return json.loads(raw) if raw else None

    def search(self, jql, fields):
        issues, token = [], None
        while True:
            body = {"jql": jql, "fields": fields, "maxResults": 100}
            if token:
                body["nextPageToken"] = token
            page = self.api("POST", "/rest/api/3/search/jql", body)
            issues += page.get("issues", [])
            token = page.get("nextPageToken")
            if not token or page.get("isLast", True):
                return issues

    def issue(self, key, fields):
        return self.api("GET", f"/rest/api/3/issue/{key}", query={"fields": ",".join(fields)})

    def transitions(self, key):
        return [{"id": t["id"], "name": t["name"]} for t in self.api("GET", f"/rest/api/3/issue/{key}/transitions").get("transitions", [])]

    def transition(self, key, transition_id):
        self.api("POST", f"/rest/api/3/issue/{key}/transitions", {"transition": {"id": str(transition_id)}})

    def set_field(self, key, field, value):
        self.api("PUT", f"/rest/api/3/issue/{key}", {"fields": {field: value}})

    def edit_fields(self, key):
        """The fields the ticket's edit screen has: the ones a PUT may set. Ids, whatever the language."""
        return set(self.api("GET", f"/rest/api/3/issue/{key}/editmeta").get("fields") or {})

    def comment(self, key, comment_id):
        return self.api("GET", f"/rest/api/3/issue/{key}/comment/{comment_id}")

    def add_comment(self, key, doc):
        return self.api("POST", f"/rest/api/3/issue/{key}/comment", {"body": doc})

    def edit_comment(self, key, comment_id, doc):
        return self.api("PUT", f"/rest/api/3/issue/{key}/comment/{comment_id}", {"body": doc})

    def myself(self):
        """Who the netrc's token belongs to: {"id": accountId, "name": displayName}."""
        me = self.api("GET", "/rest/api/3/myself") or {}
        if not me.get("accountId"):
            raise JiraError("Jira 的 /myself 沒有回帳號 ID")
        return {"id": me["accountId"], "name": me.get("displayName") or ""}


TICKET_FIELDS = ["summary", "status", "resolutiondate", "assignee"]

# Nodes of Jira's document format (a description) that end a line of their own.
ADF_BLOCKS = {"paragraph", "heading", "listItem", "blockquote", "codeBlock", "tableRow", "rule", "panel"}


def adf_text(doc):
    """A description as plain text: the words of Jira's document format, a line break after each
    block; a plain string (older API) as it is; nothing for an empty description."""
    if isinstance(doc, str):
        return doc.strip()
    out = []

    def walk(node):
        if isinstance(node, list):
            for child in node:
                walk(child)
            return
        if not isinstance(node, dict):
            return
        kind, attrs = node.get("type"), node.get("attrs") or {}
        if kind == "text":
            out.append(str(node.get("text", "")))
        elif kind == "hardBreak":
            out.append("\n")
        elif kind in ("mention", "emoji"):
            out.append(str(attrs.get("text", "")))
        elif kind in ("inlineCard", "blockCard"):
            out.append(str(attrs.get("url", "")))
        walk(node.get("content", []))
        if kind in ADF_BLOCKS:
            out.append("\n")
    walk(doc)
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def parse_issue(issue, points_field, hours_field=""):
    """The part of an issue the plugin keeps. With `hours_field` (only then): the actual hours as a
    number (`jiraHours`, None when empty or not a number) and whether the answer had the field at all
    (`jiraHoursSeen`): a field missing from the answer could not be read, which is not the same as empty."""
    f = issue.get("fields", {})
    status = f.get("status") or {}
    points = f.get(points_field)
    parsed = {
        "key": issue["key"],
        "summary": f.get("summary") or "",
        "status": status.get("name") or "",
        "done": (status.get("statusCategory") or {}).get("key") == "done",
        # new / indeterminate / done: what the panel colours the status by.
        "statusCategory": (status.get("statusCategory") or {}).get("key") or "",
        "estimate": float(points) if isinstance(points, (int, float)) else None,
        "resolutionDate": (f.get("resolutiondate") or "")[:10] or None,
        "owner": owner(f),
    }
    if hours_field:
        hours = f.get(hours_field)
        parsed["jiraHours"] = float(hours) if isinstance(hours, (int, float)) and not isinstance(hours, bool) else None
        parsed["jiraHoursSeen"] = hours_field in f
    return parsed


def owner(fields):
    """Who the ticket is assigned to: {"id", "name"}; {"id": None} when Jira says nobody; None
    when the answer has no assignee field (not asked for, or not visible): not known."""
    if "assignee" not in fields:
        return None
    a = fields["assignee"]
    if a is None:
        return {"id": None}
    if not isinstance(a, dict) or not a.get("accountId"):
        return None
    return {"id": a["accountId"], "name": a.get("displayName") or ""}
