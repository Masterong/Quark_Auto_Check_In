import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from checkIn_Quark import QuarkAPIError
from quark_signin import (
    _blank_row,
    _notify_line,
    _row_from_info,
    annotate,
    looks_like_credential_error,
    main,
    notify,
    render_summary,
    write_step_summary,
)


GOOD_INFO = {
    "88VIP": False,
    "total_capacity": 12_300_000_000,
    "cap_composition": {"sign_reward": 500_000_000},
    "cap_sign": {
        "sign_daily": True,
        "sign_daily_reward": 209_715_200,
        "sign_progress": 4,
        "sign_target": 7,
    },
}

UNSIGNED_INFO = {
    "88VIP": True,
    "total_capacity": 2_048,
    "cap_composition": {},
    "cap_sign": {
        "sign_daily": False,
        "sign_progress": 1,
        "sign_target": 7,
    },
}

NO_NOTIFY_ENV = {
    "BARK_KEY": "",
    "SCT_SENDKEY": "",
    "PUSHPLUS_TOKEN": "",
    "TG_BOT_TOKEN": "",
    "TG_CHAT_ID": "",
    "NOTIFY_ON": "",
}


class StubClient:
    """Minimal stand-in for CheckIn's Quark client."""

    def __init__(self, account, info=None, sign_text="✅ 签到成功", error=None):
        self.account = account
        self.info = GOOD_INFO if info is None else info
        self.sign_text = sign_text
        self.error = error
        self.sign_calls = 0
        self.probe_calls = 0

    def get_growth_info(self):
        self.probe_calls += 1
        return self.info

    def do_sign(self):
        self.sign_calls += 1
        if self.error:
            raise self.error
        return self.sign_text


def run_main(entries, factory, tmp_dir, mode="sign"):
    env = dict(NO_NOTIFY_ENV, GITHUB_STEP_SUMMARY=os.path.join(tmp_dir, "summary.md"), GITHUB_ACTIONS="")
    with mock.patch.dict(os.environ, env, clear=False):
        with redirect_stdout(io.StringIO()):
            code = main(entries, client_factory=factory, mode=mode)
    return code


class AnnotationTests(unittest.TestCase):
    def test_no_annotation_outside_github_actions(self):
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""}, clear=False):
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                annotate("error", "boom", title="坏了")
        self.assertEqual(buffer.getvalue(), "")

    def test_error_annotation_escapes_newlines(self):
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}, clear=False):
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                annotate("error", "第一行\n第二行", title="凭证失效")
        self.assertEqual(
            buffer.getvalue().strip(),
            "::error title=凭证失效::第一行%0A第二行",
        )


class CredentialHintTests(unittest.TestCase):
    def test_recognises_credential_errors(self):
        self.assertTrue(looks_like_credential_error("凭证失效"))
        self.assertTrue(looks_like_credential_error("HTTP 401 unauthorized"))

    def test_does_not_flag_network_errors(self):
        self.assertFalse(looks_like_credential_error("查询签到状态网络失败（Timeout）"))


class SummaryTests(unittest.TestCase):
    def test_summary_lists_every_account(self):
        rows = [
            {"user": "张三", "status": "success", "reward": "200.00 MB",
             "progress": "4/7", "capacity": "11.46 GB", "detail": "签到成功"},
            {"user": "李四", "status": "credential", "reward": "-",
             "progress": "-", "capacity": "-", "detail": "凭证失效 | 需重新抓包"},
        ]
        markdown = render_summary(rows)
        self.assertIn("✅ 签到成功", markdown)
        self.assertIn("🔑 凭证失效", markdown)
        self.assertIn("凭证失效 \\| 需重新抓包", markdown)
        self.assertIn("账号总数：2，需要处理：1", markdown)

    def test_probe_mode_uses_check_heading(self):
        markdown = render_summary(
            [{"user": "账号1", "status": "valid", "detail": "凭证有效"}], mode="probe"
        )
        self.assertIn("夸克凭证检查", markdown)
        self.assertIn("✅ 凭证有效", markdown)

    def test_write_step_summary_appends(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "summary.md")
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}, clear=False):
                self.assertTrue(write_step_summary("第一行\n"))
                self.assertTrue(write_step_summary("第二行\n"))
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "第一行\n第二行\n")

    def test_write_step_summary_without_env_is_noop(self):
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""}, clear=False):
            self.assertFalse(write_step_summary("x"))


class _FakeResponse:
    """Stand-in for requests.Response used by notify()."""

    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.content = b"{}"

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class NotifyTests(unittest.TestCase):
    def test_no_channels_configured_returns_empty(self):
        with mock.patch.dict(os.environ, NO_NOTIFY_ENV, clear=False):
            self.assertEqual(notify("标题", "内容"), [])

    def _run_serverchan(self, response):
        session = mock.MagicMock()
        session.post.return_value = response
        env = dict(NO_NOTIFY_ENV, SCT_SENDKEY="SCTtest")
        with (
            mock.patch.dict(os.environ, env, clear=False),
            mock.patch("quark_signin.requests.Session", return_value=session),
        ):
            return notify("标题", "内容")

    def test_serverchan_code_zero_counts_as_delivered(self):
        self.assertEqual(self._run_serverchan(_FakeResponse({"code": 0})), ["Server酱"])

    def test_serverchan_error_code_is_not_counted(self):
        response = _FakeResponse({"code": 40001, "message": "bad key"})
        self.assertEqual(self._run_serverchan(response), [])


class NotifyLineTests(unittest.TestCase):
    """推送正文必须回答「本轮加了多少空间」和「现在总空间多大」。"""

    def test_success_line_shows_gain_and_total_space(self):
        row = _row_from_info("落浮津", GOOD_INFO, "success", "签到成功")
        line = _notify_line(row, "sign")
        self.assertIn("本轮 +200.00 MB", line)
        self.assertIn("总空间 11.46 GB", line)
        self.assertIn("连签 4/7", line)

    def test_already_signed_line_does_not_claim_a_gain(self):
        row = _row_from_info("落浮津", GOOD_INFO, "already", "今日已签到")
        line = _notify_line(row, "sign")
        self.assertIn("今日已签过，本轮未新增", line)
        self.assertNotIn("本轮 +", line)

    def test_probe_line_marks_reward_as_pending(self):
        row = _row_from_info("落浮津", UNSIGNED_INFO, "valid", "凭证有效")
        line = _notify_line(row, "probe")
        self.assertIn("今日未签到", line)
        self.assertNotIn("奖励 -", line)

    def test_failed_line_keeps_reason_without_space_noise(self):
        row = _blank_row(1)
        row.update({"status": "failed", "detail": "接口超时"})
        line = _notify_line(row, "sign")
        self.assertIn("接口超时", line)
        self.assertNotIn("总空间", line)


class MainTests(unittest.TestCase):
    def test_missing_secret_returns_config_error_with_guidance(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = run_main("", lambda account: StubClient(account), tmp_dir=tmp)
            self.assertEqual(code, 2)
            with open(os.path.join(tmp, "summary.md"), encoding="utf-8") as handle:
                summary = handle.read()
        self.assertIn("COOKIE_QUARK", summary)

    def test_successful_sign_in_reports_reward_and_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = StubClient({"user": "账号"})

            def factory(account):
                client.account = account
                return client

            code = run_main("user=账号;kps=1;sign=1;vcode=1;", factory, tmp_dir=tmp)
            self.assertEqual(code, 0)
            self.assertEqual(client.sign_calls, 1)
            with open(os.path.join(tmp, "summary.md"), encoding="utf-8") as handle:
                summary = handle.read()
        self.assertIn("200.00 MB", summary)
        self.assertIn("4/7", summary)
        self.assertIn("✅ 签到成功", summary)

    def test_already_signed_is_marked_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = StubClient({"user": "账号"}, sign_text="✅ 今日已签到 +200.00 MB，连签进度（4/7）")

            def factory(account):
                client.account = account
                return client

            code = run_main("user=账号;kps=1;sign=1;vcode=1;", factory, tmp_dir=tmp)
            self.assertEqual(code, 0)
            with open(os.path.join(tmp, "summary.md"), encoding="utf-8") as handle:
                summary = handle.read()
        self.assertIn("🟢 今日已签", summary)

    def test_push_message_carries_space_gain_and_total(self):
        captured = {}

        def fake_notify(title, message):
            captured["title"] = title
            captured["message"] = message
            return ["Server酱"]

        client = StubClient({"user": "账号"})

        def factory(account):
            client.account = account
            return client

        with tempfile.TemporaryDirectory() as tmp:
            env = dict(
                NO_NOTIFY_ENV,
                GITHUB_STEP_SUMMARY=os.path.join(tmp, "summary.md"),
                GITHUB_ACTIONS="",
                NOTIFY_ON="always",
            )
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("quark_signin.notify", side_effect=fake_notify),
                redirect_stdout(io.StringIO()),
            ):
                code = main("user=账号;kps=1;sign=1;vcode=1;", client_factory=factory)

        self.assertEqual(code, 0)
        self.assertIn("本轮 +200.00 MB", captured["message"])
        self.assertIn("总空间 11.46 GB", captured["message"])

    def test_credential_failure_is_classified_and_fails_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = StubClient(
                {"user": "账号"}, error=QuarkAPIError("凭证已过期，请重新登录")
            )

            def factory(account):
                client.account = account
                return client

            code = run_main("user=账号;kps=1;sign=1;vcode=1;", factory, tmp_dir=tmp)
            self.assertEqual(code, 1)
            with open(os.path.join(tmp, "summary.md"), encoding="utf-8") as handle:
                summary = handle.read()
        self.assertIn("🔑 凭证失效", summary)

    def test_one_bad_account_does_not_stop_the_next(self):
        seen = []

        def factory(account):
            seen.append(account["user"])
            if account["user"] == "坏账号":
                return StubClient(account, error=QuarkAPIError("凭证失效"))
            return StubClient(account)

        raw = "user=坏账号;kps=1;sign=1;vcode=1;\nuser=好账号;kps=2;sign=2;vcode=2;"
        with tempfile.TemporaryDirectory() as tmp:
            code = run_main(raw, factory, tmp_dir=tmp)
        self.assertEqual(code, 1)
        self.assertEqual(seen, ["坏账号", "好账号"])

    def test_probe_mode_does_not_sign(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = StubClient({"user": "账号"}, info=UNSIGNED_INFO)

            def factory(account):
                client.account = account
                return client

            code = run_main(
                "user=账号;kps=1;sign=1;vcode=1;", factory, mode="probe", tmp_dir=tmp
            )
            self.assertEqual(code, 0)
            self.assertEqual(client.sign_calls, 0)
            self.assertEqual(client.probe_calls, 1)
            with open(os.path.join(tmp, "summary.md"), encoding="utf-8") as handle:
                summary = handle.read()
        self.assertIn("夸克凭证检查", summary)
        self.assertIn("今日尚未签到", summary)

    def test_summary_read_failure_does_not_mask_success(self):
        class UnreadableClient(StubClient):
            def get_growth_info(self):
                raise QuarkAPIError("查询签到状态网络失败（ConnectionError）")

        with tempfile.TemporaryDirectory() as tmp:
            client = UnreadableClient({"user": "账号"})

            def factory(account):
                client.account = account
                return client

            code = run_main("user=账号;kps=1;sign=1;vcode=1;", factory, tmp_dir=tmp)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
