import hashlib
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Tuple

import requests


def _get_config() -> Tuple[str, str, str, str]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    cf_url = os.environ.get("CLOUDFLARE_URL", "").strip()
    api_base = f"https://api.telegram.org/bot{token}" if token else ""
    return token, chat_id, cf_url, api_base


def _configured() -> bool:
    token, chat_id, _, _ = _get_config()
    return bool(token and chat_id)


def send_message(text: str) -> bool:
    _, chat_id, _, api_base = _get_config()
    if not _configured():
        print(f"[TELEGRAM DISABLED] {text}")
        return False

    try:
        chunk = (text or "").strip()[:4000]
        resp = requests.post(
            f"{api_base}/sendMessage",
            json={"chat_id": chat_id, "text": chunk},
            timeout=20,
        )
        return resp.ok
    except Exception as exc:
        print(f"[TELEGRAM ERROR] {exc}")
        return False


def send_media_or_link(file_path: str, caption: str = "") -> bool:
    path = Path(file_path)
    if not path.exists():
        return send_message(f"{caption}\n(File missing: {file_path})")

    _, chat_id, cf_url, api_base = _get_config()
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > 48:
        hint = f"\nCloudflare endpoint: {cf_url}" if cf_url else ""
        return send_message(
            f"{caption}\nOutput exceeds Telegram 50 MB limit ({size_mb:.1f} MB): {path.name}{hint}"
        )

    if not _configured():
        print(f"[TELEGRAM MEDIA DISABLED] {file_path} | {caption}")
        return False

    ext = path.suffix.lower()
    endpoint = "sendDocument"
    field = "document"
    if ext in {".mp4", ".mov", ".webm"}:
        endpoint, field = "sendVideo", "video"
    elif ext in {".png", ".jpg", ".jpeg", ".webp"}:
        endpoint, field = "sendPhoto", "photo"

    try:
        with path.open("rb") as fh:
            resp = requests.post(
                f"{api_base}/{endpoint}",
                data={"chat_id": chat_id, "caption": caption[:1000]},
                files={field: fh},
                timeout=90,
            )
        return resp.ok
    except Exception as exc:
        print(f"[TELEGRAM MEDIA ERROR] {exc}")
        return False


def _latest_update_offset(api_base: str) -> int:
    try:
        resp = requests.get(f"{api_base}/getUpdates", params={"timeout": 0}, timeout=15)
        if resp.ok:
            results = resp.json().get("result", [])
            if results:
                return int(results[-1]["update_id"]) + 1
    except Exception:
        pass
    return 0


def _answer_callback(api_base: str, callback_id: str, text: str) -> None:
    try:
        requests.post(
            f"{api_base}/answerCallbackQuery",
            json={"callback_query_id": callback_id, "text": text},
            timeout=10,
        )
    except Exception:
        pass


def _poll_worker_approval(cf_url: str, token: str, nonce: str, deadline: float) -> str:
    """Poll the Cloudflare Worker (which receives Telegram button taps via webhook and stores
    them in KV). Returns 'yes', 'no', 'unsupported' or 'timeout'.
    Needed because getUpdates returns HTTP 409 whenever a webhook is set."""
    key = hashlib.sha256(token.encode()).hexdigest()
    base = cf_url.rstrip("/")
    while time.time() < deadline:
        try:
            r = requests.get(f"{base}/approval", params={"nonce": nonce, "key": key}, timeout=15)
            if r.status_code in (501, 404):
                return "unsupported"
            if r.ok:
                answer = r.text.strip().lower()
                if answer in ("yes", "no"):
                    return answer
        except Exception:
            pass
        time.sleep(3)
    return "timeout"


def request_approval(action_description: str, timeout_sec: int = 180) -> bool:
    """Ask the user Yes/No via Telegram before dangerous edits/deletions.

    Two transports:
    - CLOUDFLARE_URL set (webhook mode): buttons carry a nonce; the Worker stores the tap in KV
      and we poll it. getUpdates cannot be used while a webhook is active (409).
    - otherwise: long-poll getUpdates directly.
    """
    token, chat_id, cf_url, api_base = _get_config()
    if not _configured():
        print(f"[APPROVAL DENIED - Telegram not configured] {action_description}")
        return False

    nonce = secrets.token_hex(6)
    use_worker = bool(cf_url)
    offset = 0 if use_worker else _latest_update_offset(api_base)
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": f"Approval Required\n\n{action_description[:3500]}\n\nAllow this action?",
        "reply_markup": {
            "inline_keyboard": [
                [
                    {"text": "Yes (Allow)", "callback_data": f"agent_approve_yes:{nonce}"},
                    {"text": "No (Block)", "callback_data": f"agent_approve_no:{nonce}"},
                ]
            ]
        },
    }

    try:
        resp = requests.post(f"{api_base}/sendMessage", json=payload, timeout=20)
        if not resp.ok:
            return False
    except Exception:
        return False

    deadline = time.time() + timeout_sec

    if use_worker:
        answer = _poll_worker_approval(cf_url, token, nonce, deadline)
        if answer == "yes":
            send_message(f"Approved: {action_description}")
            return True
        if answer == "no":
            send_message(f"Blocked: {action_description}")
            return False
        if answer == "unsupported":
            send_message(
                "Approval Worker endpoint missing (deploy the updated cloudflare_worker.js with a "
                f"KV binding named APPROVALS). Action blocked safely:\n{action_description}"
            )
            return False
        send_message(f"Approval timed out ({timeout_sec}s). Action blocked:\n{action_description}")
        return False

    while time.time() < deadline:
        try:
            poll = requests.get(
                f"{api_base}/getUpdates",
                params={"offset": offset, "timeout": 15},
                timeout=25,
            )
            if poll.status_code == 409:
                send_message(
                    "Approval polling conflict (409): a Telegram webhook is active. Set the "
                    "CLOUDFLARE_URL secret to your Worker URL so approvals work via the Worker. "
                    f"Action blocked safely:\n{action_description}"
                )
                return False
            if not poll.ok:
                time.sleep(2)
                continue

            for upd in poll.json().get("result", []):
                offset = int(upd["update_id"]) + 1

                cb = upd.get("callback_query")
                if cb:
                    from_chat = str(cb.get("message", {}).get("chat", {}).get("id", ""))
                    data = str(cb.get("data", ""))
                    if from_chat == chat_id and data.endswith(f":{nonce}"):
                        if data.startswith("agent_approve_yes"):
                            _answer_callback(api_base, cb["id"], "Approved.")
                            send_message(f"Approved: {action_description}")
                            return True
                        if data.startswith("agent_approve_no"):
                            _answer_callback(api_base, cb["id"], "Blocked.")
                            send_message(f"Blocked: {action_description}")
                            return False

                msg = upd.get("message")
                if msg and str(msg.get("chat", {}).get("id", "")) == chat_id:
                    text = str(msg.get("text", "")).strip().lower()
                    if text in {"yes", "y", "approve"}:
                        send_message(f"Approved: {action_description}")
                        return True
                    if text in {"no", "n", "deny", "cancel"}:
                        send_message(f"Blocked: {action_description}")
                        return False
        except Exception:
            time.sleep(2)

    send_message(f"Approval timed out ({timeout_sec}s). Action blocked:\n{action_description}")
    return False
