#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch latest GitHub Actions run metadata for scan.yml / review.yml / policy-macro.yml.

Read-only: prints JSON to stdout or writes --out path.
Graceful empty output when GITHUB_TOKEN or GITHUB_REPOSITORY is unset.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
from pathlib import Path

WORKFLOWS = {
    "scan": "scan.yml",
    "review": "review.yml",
    "policy": "policy-macro.yml",
    "intraday": "intraday-quotes.yml",
}


def _fetch(token: str, repo: str, wf: str, timeout: int = 20) -> dict:
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/runs?per_page=10"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "cn-dashboard-fetch-runtimes",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_runtimes(token: str, repo: str) -> dict:
    out = {}
    self_run_id = str(os.environ.get("GITHUB_RUN_ID") or "").strip()
    for key, wf in WORKFLOWS.items():
        entry = {"latest": None, "last_success": None, "error": None}
        try:
            data = _fetch(token, repo, wf)
            runs = data.get("workflow_runs") or []
            if runs:
                r = runs[0]
                is_self_running = bool(self_run_id) and str(r.get("id") or "") == self_run_id and r.get("status") != "completed"
                status = "completed" if is_self_running else r.get("status")
                conclusion = "success" if is_self_running else r.get("conclusion")
                entry["latest"] = {
                    "run_id": r.get("id"),
                    "status": status,
                    "conclusion": conclusion,
                    "created_at": r.get("created_at"),
                    "updated_at": r.get("updated_at"),
                    "head_sha": (r.get("head_sha") or "")[:12] or None,
                    "event": r.get("event"),
                    "html_url": r.get("html_url"),
                }
                if is_self_running:
                    entry["last_success"] = {
                        "run_id": r.get("id"),
                        "completed_at": r.get("updated_at") or r.get("created_at"),
                        "head_sha": (r.get("head_sha") or "")[:12] or None,
                    }
            if entry["last_success"] is None:
                for r in runs:
                    if r.get("conclusion") == "success":
                        entry["last_success"] = {
                            "run_id": r.get("id"),
                            "completed_at": r.get("updated_at") or r.get("created_at"),
                            "head_sha": (r.get("head_sha") or "")[:12] or None,
                        }
                        break
        except Exception as e:
            entry["error"] = {"type": type(e).__name__, "message": str(e)}
        out[key] = entry
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="", help="Optional output JSON path")
    args = ap.parse_args()

    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not token or not repo:
        res = {k: {"latest": None, "last_success": None, "error": None} for k in WORKFLOWS}
    else:
        res = fetch_runtimes(token, repo)

    txt = json.dumps(res, indent=2, ensure_ascii=False)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
