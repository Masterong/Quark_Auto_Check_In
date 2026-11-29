"""夸克网盘签到入口：批量账号 + 结果摘要 + 失败注解 + 可选推送。

设计说明
--------
本文件是本仓库对上游 ``checkIn_Quark.py`` 的"外壳"，刻意不改动上游文件：

- 参数解析、接口请求、签到判断等核心逻辑全部 ``import`` 复用上游，不复制第二份；
- 这里只负责上游没有的部分：多账号循环、错误分类、GitHub Actions 注解、
  运行摘要表格（Summary）、可选推送通知、以及 ``--probe`` 凭证自检。

好处是上游每周自动合并时，本文件与上游文件互不重叠，几乎不会冲突；
签到规则一旦上游有修，也会自动跟随。

退出码（workflow 与 README 共用）：

    0  全部账号签到成功或今日已签到
    1  至少一个账号失败（配置、凭证或接口问题）
    2  COOKIE_QUARK 未配置或内容为空
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Callable, Iterable, Optional
from urllib.parse import quote

import requests

from checkIn_Quark import (
    ConfigError,
    Quark,
    QuarkAPIError,
    parse_account,
    split_account_entries,
)


EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_CONFIG = 2

# 凭证失效的常见措辞：用来把"接口临时异常"和"参数过期"分开，
# 前者等下次重试即可，后者必须重新抓包。
CREDENTIAL_HINTS = (
    "凭证",
    "未授权",
    "登录",
    "失效",
    "过期",
    "unauthorized",
    "forbidden",
    "token",
    "sign error",
    "vcode",
)

STATUS_LABELS = {
    "success": "✅ 签到成功",
    "already": "🟢 今日已签",
    "credential": "🔑 凭证失效",
    "config": "⚪ 配置有误",
    "failed": "❌ 失败",
    "valid": "✅ 凭证有效",
}


# ---------------------------------------------------------------------------
# GitHub Actions 注解与摘要
# ---------------------------------------------------------------------------

def _escape_command_value(value: str) -> str:
    """Escape a value for GitHub Actions workflow commands."""

    return (
        str(value)
        .replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
    )


def annotate(level: str, message: str, title: Optional[str] = None) -> None:
    """Emit an Actions annotation so the failure reason shows on a phone.

    Outside GitHub Actions (local run, unit tests) this does nothing, so the
    script behaves identically when run by hand.
    """

    if os.getenv("GITHUB_ACTIONS", "").strip().lower() != "true":
        return
    command = f"::{level}"
    if title:
        command += f" title={_escape_command_value(title)}"
    command += f"::{_escape_command_value(message)}"
    print(command, flush=True)


def write_step_summary(markdown: str) -> bool:
    """Append Markdown to the job summary when running in a workflow."""

    path = os.getenv("GITHUB_STEP_SUMMARY", "").strip()
    if not path:
        return False
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(markdown)
        return True
    except OSError as exc:
        print(f"⚠️ 写入运行摘要失败：{exc}")
        return False


def _timestamp() -> str:
    """Local time with an explicit timezone label."""

    offset_hours = -time.timezone / 3600
    if offset_hours == 8:
        label = "北京时间"
    elif offset_hours == 0:
        label = "UTC"
    else:
        label = f"UTC{offset_hours:+g}"
    return f"{time.strftime('%Y-%m-%d %H:%M', time.localtime())} {label}"


def render_summary(rows: Iterable[dict], mode: str = "sign") -> str:
    """Build the Markdown table shown at the bottom of a workflow run."""

    rows = list(rows)
    failures = [
        row for row in rows
        if row.get("status") in ("failed", "credential", "config")
    ]
    if mode == "probe":
        heading = "## 🔍 夸克凭证检查"
    elif failures:
        heading = "## ⚠️ 夸克网盘签到未全部完成"
    else:
        heading = "## ✅ 夸克网盘签到完成"

    lines = [
        heading,
        "",
        f"- 执行时间：{_timestamp()}",
        f"- 账号总数：{len(rows)}，需要处理：{len(failures)}",
        "",
        "| 账号 | 状态 | 今日奖励 | 连签进度 | 总容量 | 说明 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            "| {user} | {label} | {reward} | {progress} | {capacity} | {detail} |".format(
                user=row.get("user", "-"),
                label=STATUS_LABELS.get(row.get("status", "failed"), "❓ 未知"),
                reward=row.get("reward") or "-",
                progress=row.get("progress") or "-",
                capacity=row.get("capacity") or "-",
                detail=(row.get("detail") or "-").replace("|", "\\|"),
            )
        )

    if failures and mode != "probe":
        lines.extend(
            [
                "",
                "> 任一账号失败时本次不写入当日成功缓存，下一次定时任务会自动重试。",
                "> 状态为「凭证失效」时，请重新抓包并更新 Secret `COOKIE_QUARK`。",
            ]
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 可选推送通知
# ---------------------------------------------------------------------------

def notify(title: str, message: str) -> list[str]:
    """Push to whichever channels are configured.

    Channels are independent: one failing never affects the sign-in result.
    """

    delivered: list[str] = []
    text = message or title
    session = requests.Session()

    bark = os.getenv("BARK_KEY", "").strip()
    if bark:
        try:
            session.get(
                f"https://api.day.app/{bark}/{quote(title, safe='')}/{quote(text, safe='')}",
                timeout=15,
            )
            delivered.append("Bark")
        except Exception as exc:
            print(f"⚠️ Bark 推送失败：{type(exc).__name__}")

    sct = os.getenv("SCT_SENDKEY", "").strip()
    if sct:
        try:
            resp = session.post(
                f"https://sctapi.ftqq.com/{sct}.send",
                data={"title": title[:32], "desp": text},
                timeout=15,
            )
            # Server酱 成功时返回 {"code": 0, ...}，失败会带 message
            try:
                payload = resp.json()
            except ValueError:
                payload = {}
            if payload.get("code") == 0:
                delivered.append("Server酱")
            else:
                reason = (
                    payload.get("message")
                    or payload.get("info")
                    or f"HTTP {resp.status_code}"
                )
                print(f"⚠️ Server酱推送失败：{reason}")
        except Exception as exc:
            print(f"⚠️ Server酱推送失败：{type(exc).__name__}")

    pushplus = os.getenv("PUSHPLUS_TOKEN", "").strip()
    if pushplus:
        try:
            session.post(
                "https://www.pushplus.plus/send",
                json={
                    "token": pushplus,
                    "title": title,
                    "content": text.replace("\n", "<br>"),
                },
                timeout=15,
            )
            delivered.append("PushPlus")
        except Exception as exc:
            print(f"⚠️ PushPlus 推送失败：{type(exc).__name__}")

    tg_token = os.getenv("TG_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TG_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        try:
            session.post(
                f"https://api.telegram.org/bot{tg_token}/sendMessage",
                json={"chat_id": tg_chat, "text": f"{title}\n{text}"},
                timeout=15,
            )
            delivered.append("Telegram")
        except Exception as exc:
            print(f"⚠️ Telegram 推送失败：{type(exc).__name__}")

    if delivered:
        print(f"📣 已推送至：{'、'.join(delivered)}")
    return delivered


# ---------------------------------------------------------------------------
# 结果行
# ---------------------------------------------------------------------------

def looks_like_credential_error(message: str) -> bool:
    """Does this error mean the captured parameters went stale?"""

    lowered = (message or "").lower()
    return any(hint in lowered for hint in CREDENTIAL_HINTS)


def _blank_row(index: int) -> dict:
    return {
        "user": f"账号{index}",
        "status": "failed",
        "reward": "-",
        "reward_bytes": 0,
        "capacity": "-",
        "capacity_bytes": 0,
        "signed": False,
        "progress": "-",
        "detail": "",
    }


def _row_from_info(user: str, info: dict, status: str, detail: str) -> dict:
    """Turn a growth-info payload into one summary row."""

    cap_sign = info.get("cap_sign") if isinstance(info.get("cap_sign"), dict) else {}
    composition = (
        info.get("cap_composition")
        if isinstance(info.get("cap_composition"), dict)
        else {}
    )
    reward_value = cap_sign.get("sign_daily_reward", 0) or 0
    reward = Quark.convert_bytes(reward_value) if reward_value else "-"
    capacity_value = info.get("total_capacity", 0) or 0
    return {
        "user": user,
        "status": status,
        "vip": "88VIP" if info.get("88VIP") else "普通用户",
        "capacity": Quark.convert_bytes(capacity_value),
        "capacity_bytes": capacity_value,
        "progress": "{}/{}".format(
            cap_sign.get("sign_progress", "?"), cap_sign.get("sign_target", "?")
        ),
        "reward": reward,
        "reward_bytes": reward_value,
        "signed": bool(cap_sign.get("sign_daily")),
        "accumulated": Quark.convert_bytes(composition.get("sign_reward", 0)),
        "detail": detail,
    }


def _safe_growth_info(client) -> Optional[dict]:
    """Read the post sign-in state; never let this break the run."""

    try:
        return client.get_growth_info()
    except Exception as exc:
        print(f"⚠️ 签到后读取成长信息失败（不影响签到结果）：{type(exc).__name__}")
        return None


def _notify_line(row: dict, mode: str = "sign") -> str:
    """Compose one account's line for the push message.

    微信通知里最想知道的是「这次加了多少空间、现在一共多大」，
    所以空间数据必须出现在正文，而不是只躺在 Summary 表格里。
    """

    user = row.get("user", "-")
    status = row.get("status", "failed")

    if status in ("failed", "credential", "config"):
        label = STATUS_LABELS.get(status, status)
        return f"- {user}：{label}，{row.get('detail') or '-'}"

    reward_bytes = row.get("reward_bytes") or 0
    capacity_bytes = row.get("capacity_bytes") or 0
    reward = Quark.convert_bytes(reward_bytes) if reward_bytes else "-"

    if mode == "probe":
        if row.get("signed"):
            head = (
                f"凭证有效，今日已签到（奖励 {reward}）"
                if reward_bytes
                else "凭证有效，今日已签到"
            )
        else:
            head = (
                f"凭证有效，今日未签到（奖励 {reward} 待领）"
                if reward_bytes
                else "凭证有效，今日未签到"
            )
    elif status == "success":
        # 本轮真正到账的增量，就是接口返回的当日签到奖励
        head = f"签到成功，本轮 +{reward}" if reward_bytes else "签到成功"
    else:
        head = "今日已签过，本轮未新增"

    extras = []
    if capacity_bytes:
        extras.append(f"总空间 {Quark.convert_bytes(capacity_bytes)}")
    progress = row.get("progress")
    if progress and progress != "-":
        extras.append(f"连签 {progress}")

    return "- {}：{}{}".format(user, head, "，" + "，".join(extras) if extras else "")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main(
    cookie_value: str | None = None,
    client_factory: Callable[[dict[str, str]], Quark] | None = None,
    mode: str = "sign",
) -> int:
    """Run every configured account and return a process-compatible exit code."""

    mode = "probe" if mode == "probe" else "sign"
    print(
        "----------夸克网盘开始签到----------"
        if mode == "sign"
        else "----------夸克凭证检查----------"
    )
    if cookie_value is None:
        cookie_value = os.getenv("COOKIE_QUARK")
    client_factory = client_factory or Quark

    try:
        entries = split_account_entries(cookie_value)
    except ConfigError as exc:
        print(f"❌ {exc}")
        annotate(
            "error",
            f"{exc}。请到仓库 Settings → Secrets and variables → Actions "
            "添加名为 COOKIE_QUARK 的 Secret。",
            title="缺少 COOKIE_QUARK",
        )
        write_step_summary(
            "## ❌ 未执行签到\n\n"
            f"原因：{exc}\n\n"
            "请到 **Settings → Secrets and variables → Actions** 添加 Secret "
            "`COOKIE_QUARK`，然后重新运行本工作流。\n"
        )
        if mode == "sign":
            notify("❌ 夸克签到未执行", f"{exc}，请配置 Secret COOKIE_QUARK")
        return EXIT_CONFIG

    print(f"✅ 检测到共 {len(entries)} 个夸克账号\n")

    rows: list[dict] = []
    failures = 0

    for index, entry in enumerate(entries, start=1):
        row = _blank_row(index)
        try:
            account = parse_account(entry, index)
            row["user"] = account["user"]
            client = client_factory(account)

            if mode == "probe":
                info = client.get_growth_info()
                signed = bool((info.get("cap_sign") or {}).get("sign_daily"))
                row = _row_from_info(
                    account["user"],
                    info,
                    "valid",
                    "凭证有效，" + ("今日已签到" if signed else "今日尚未签到"),
                )
                print(f"🔍 第 {index} 个账号：{row['detail']}，连签进度 {row['progress']}")
            else:
                text = client.do_sign()
                print(f"🙍🏻‍♂️ 第 {index} 个账号\n{text}\n")
                already = "今日已签到" in text
                status = "already" if already else "success"
                detail = "今日已签到" if already else "签到成功"
                info = _safe_growth_info(client)
                if info is None:
                    row.update({"status": status, "detail": detail})
                else:
                    row = _row_from_info(account["user"], info, status, detail)
        except ConfigError as exc:
            failures += 1
            row.update({"status": "config", "detail": str(exc)})
            print(f"❌ 第 {index} 个账号配置有误：{exc}")
            annotate("error", f"第 {index} 个账号配置有误：{exc}", title="账号配置有误")
        except (QuarkAPIError, KeyError, TypeError, ValueError) as exc:
            failures += 1
            message = str(exc)
            status = "credential" if looks_like_credential_error(message) else "failed"
            row.update({"status": status, "detail": message})
            print(f"❌ 第 {index} 个账号失败：{message}")
            if status == "credential":
                annotate(
                    "error",
                    f"第 {index} 个账号凭证失效：{message}。"
                    "请重新抓包后更新 Secret COOKIE_QUARK。",
                    title="凭证失效，需要重新抓包",
                )
            else:
                annotate(
                    "error",
                    f"第 {index} 个账号签到失败：{message}",
                    title="签到失败",
                )
        except Exception as exc:  # 后续账号继续跑，不被单点异常打断
            failures += 1
            row.update(
                {"status": "failed", "detail": f"未知错误：{type(exc).__name__}"}
            )
            print(f"❌ 第 {index} 个账号未知错误：{type(exc).__name__}")
            annotate(
                "error",
                f"第 {index} 个账号出现未知错误：{type(exc).__name__}",
                title="脚本异常",
            )
        rows.append(row)

    write_step_summary(render_summary(rows, mode=mode))

    need_alert = any(
        row.get("status") in ("failed", "credential", "config") for row in rows
    )
    notify_mode = os.getenv("NOTIFY_ON", "always").strip().lower()
    if need_alert or notify_mode in ("always", "all", "true", "1", "yes"):
        if mode == "probe":
            # 自检模式不签到，标题必须如实说明，避免误以为今日已完成签到
            title = "⚠️ 夸克凭证自检异常" if need_alert else "🔍 夸克凭证自检正常"
        else:
            title = "⚠️ 夸克签到异常" if need_alert else "✅ 夸克签到完成"
        detail_lines = [_notify_line(row, mode) for row in rows]
        notify(title, "\n".join(detail_lines))

    print(f"\n----------执行完毕：成功 {len(entries) - failures}，失败 {failures}----------")
    return EXIT_PARTIAL if failures else EXIT_OK


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="夸克网盘每日签到（从环境变量 COOKIE_QUARK 读取账号）"
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="只检查凭证是否有效，不提交签到",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    arguments = _parse_args()
    sys.exit(main(mode="probe" if arguments.probe else "sign"))
