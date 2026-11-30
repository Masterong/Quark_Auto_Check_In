# ⭐️ 夸克网盘自动签到

![Auto Check In](https://github.com/Masterong/Quark_Auto_Check_In/actions/workflows/quark_signin.yml/badge.svg) ![CI](https://github.com/Masterong/Quark_Auto_Check_In/actions/workflows/ci.yml/badge.svg) ![License](https://img.shields.io/github/license/Masterong/Quark_Auto_Check_In)

用 GitHub 的免费云端每天自动签到，领夸克网盘的签到空间奖励。不用开电脑、不用装软件、不用自己的手机一直在线。

支持单账号和多账号；某个账号出问题不会影响其他账号。

> **当前状态**：代码和流程都已就绪，只差一个 Secret（`COOKIE_QUARK`）。没配置前任务每次都会在 30 秒内以退出码 2 结束 —— 这不是故障，是在提示“还没填账号”。

---

## 🚦 三步跑通

### 第 1 步：抓包，拿到签到参数

夸克没有网页签到入口，只能从手机 App 的一次真实请求里把参数“抄”出来。这一步需要做**一次**，之后凭证有效期内不用再碰。

新版夸克 App 对 HTTPS 证书校验很严，手机上仅安装普通用户证书通常抓不到。**所以推荐用模拟器 + 系统证书**，不需要 Root 自己的手机。

需要准备：**MuMu 模拟器**（[官网](https://mumu.163.com/)）和 **ProxyPin**（[GitHub](https://github.com/wanghongenpin/proxypin)）。

1. 安装并打开 **MuMu 模拟器**。
2. 在 MuMu 右上角设置里找到 **Root 权限**，开启，然后重启模拟器。
3. 在模拟器里装两个 App：**夸克** 和 **ProxyPin**（把安装包拖进模拟器窗口即可）。
4. 打开 ProxyPin，按它的提示安装 HTTPS 证书。
5. **关键一步**：把这本证书装成 **系统证书**（不是“用户证书”）。ProxyPin 内一般有“安装到系统证书”的入口；如果没有，把证书文件放到 `/system/etc/security/cacerts/` 目录下（需要 Root 权限的文件管理器）。
6. 打开 ProxyPin 的抓包开关，然后打开夸克 App，登录你的账号。
7. 在夸克里进入 **网盘 → 签到 / 领空间** 页面，点一下签到（或让它自己刷新）。
8. 回到 ProxyPin，搜索域名：

```text
drive-m.quark.cn
```

9. 找到这样一条请求（路径里带 `growth` 或 `reward`）：

```text
https://drive-m.quark.cn/1/clouddrive/act/growth/reward?...
```

10. **复制这条请求的完整 URL**（长按 → 复制 URL），整段都要，不要手动改任何一个字符。

> ⚠️ 抓不到夸克的请求、或者 ProxyPin 里出现 SSL / Certificate 报错，基本都是证书没装成**系统证书**。回到第 5 步重来。

### 第 2 步：把参数存进 Secret

1. 打开你的仓库 **Settings**（仓库顶部菜单）。
2. 左侧找到 **Secrets and variables → Actions**。
3. 点 **New repository secret**。
4. Name 填：`COOKIE_QUARK`（必须一模一样，全大写）。
5. Secret 填下面这一行，把 `粘贴你的URL` 换成刚复制的地址：

```text
user=我的账号; url=粘贴你的URL;
```

多个账号就写多行（换行分隔），每行一套：

```text
user=账号一; url=https://...;
user=账号二; url=https://...;
```

> 老的写法也还能用：`user=张三; kps=xxx; sign=xxx; vcode=xxx;`，但推荐直接用完整 URL，不容易抄错。

### 第 3 步：先自检，再签到

1. 点仓库顶部 **Actions** → 左侧 **夸克网盘每日签到** → 右侧 **Run workflow**。
2. 下拉框选 **probe**（只检查凭证，不签到），点绿色按钮运行。
3. 等 1 分钟，点进这次运行，看页面底部的 **Summary** 表格：
   - 显示 `✅ 凭证有效` → 参数没问题，直接做下面第 4 步；
   - 显示 `🔑 凭证失效` → 参数抄错了或已过期，回到第 1 步重抓。
4. 再跑一次，这次模式选 **sign**（正常签到）。

跑通之后就不用管了，**每天北京时间 05:00 自动签，09:00 失败再补一次**。

---

## 📊 结果在哪里看

每次运行完，点进 Actions 里那次运行，页面下方有一张表格：

| 账号 | 状态 | 今日奖励 | 连签进度 | 总容量 | 说明 |
| --- | --- | --- | --- | --- | --- |
| 我的账号 | ✅ 签到成功 | 200.00 MB | 4/7 | 12.30 GB | 签到成功 |

状态含义：

| 状态 | 含义 | 要做什么 |
| --- | --- | --- |
| ✅ 签到成功 | 今天刚签上 | 无 |
| 🟢 今日已签 | 之前签过了，今天不会重复请求 | 无 |
| 🔑 凭证失效 | 参数过期或抄错 | 回第 1 步重新抓包，更新 Secret |
| ⚪ 配置有误 | Secret 里的格式有问题 | 检查是否有 `user=`、`url=`、分号 |
| ❌ 失败 | 接口临时异常或被限流 | 09:00 会自动再试一次，不用管 |

日志里如果出现红色注解，标题会直接写原因，比如“缺少 COOKIE_QUARK”“凭证失效，需要重新抓包”。

---

## 📣 手机收到结果（可选）

不配置也能正常签到，只是要自己去网页看。想收到推送，就再加对应的 Secret：

| Secret 名 | 用途 | 哪里拿 |
| --- | --- | --- |
| `BARK_KEY` | iOS 推送 | [bark.day.app](https://bark.day.app) |
| `SCT_SENDKEY` | 微信（Server酱） | [sct.ftqq.com](https://sct.ftqq.com) |
| `PUSHPLUS_TOKEN` | 微信（PushPlus） | [pushplus.plus](https://www.pushplus.plus) |
| `TG_BOT_TOKEN` + `TG_CHAT_ID` | Telegram | @BotFather 建机器人后拿 chat id |

默认**每天推送一条**（`NOTIFY_ON=always`）：成功推「✅ 夸克签到完成 + 空间/连签」，失败推「⚠️ 夸克签到异常 + 原因」。想恢复安静模式，到 **Settings → Secrets and variables → Actions → Variables** 新建变量 `NOTIFY_ON`，值填 `error`。

**当前启用：微信（Server酱）**。配置只要一步：

1. 打开 [sct.ftqq.com](https://sct.ftqq.com) 用微信扫码登录，复制 `SendKey`（形如 `SCTxxxxxx`）；
2. 仓库 **Settings → Secrets and variables → Actions → Secrets → New repository secret**，名字填 `SCT_SENDKEY`，值粘 SendKey；
3. 微信关注「方糖」服务号，消息就从这里来。

Server酱 Turbo 免费版每天 5 条，本仓库一天最多用 2 条（5 点 1 条；若 5 点失败，9 点兜底再 1 条），够用。

---

## 🔁 每天怎么跑

| 时间（北京时间） | 动作 |
| --- | --- |
| 05:00 | 正常签到，随机延迟 0–60 秒 |
| 09:00 | 只有主班失败时才真正签到；主班成功就直接跳过 |
| 每周一 11:00 | 自动把上游仓库的新修复合并进来 |
| 每月 1 日 | 打一次保活标记，防止 GitHub 冻结定时任务 |

**时间为什么定这么早**：GitHub 的定时任务走公共队列，**不保证准点**，实测延迟 7–13 小时是常态（这个仓库的历史记录里就有拖 8 小时以上的）。主班放在 05:00，是为了让十几小时的延迟仍落在当天内，留足跨日余量。所以你实际收到通知的时间大概是上午 11 点到下午 5 点之间，不是 05:00 整——这只影响“几点收到消息”，不影响签到结果，当天签上就算连签。

当天所有账号成功后会写一个“今日已完成”标记，重复运行不会重复请求接口，避免触发风控。兜底班次也靠这个标记判断要不要真跑。

---

## 🧭 退出码

| 退出码 | 含义 | 处理 |
| --- | --- | --- |
| 0 | 全部成功或今日已签 | 无 |
| 1 | 至少一个账号失败 | 看 Summary 表格和红色注解 |
| 2 | `COOKIE_QUARK` 没配置或为空 | 按第 2 步添加 Secret |

本地想看更细的信息，可以装好依赖后执行：

```bash
pip install -r requirements.txt
set COOKIE_QUARK=user=测试; url=https://...   # Windows
python quark_signin.py --probe                # 只检查凭证
python quark_signin.py                        # 真正签到
python -m unittest discover -s tests -v       # 跑测试
```

---

## ❓ 常见问题

**换了夸克账号 / 重新登录了，要做什么？**
重新抓一次包，更新 `COOKIE_QUARK` 就行，代码不用改。

**凭证能用多久？**
官方没有明确期限，经验上是几个月。出现连续的“凭证失效”就是到期了，重抓即可。

**定时不准时？**
GitHub 的定时器在高峰期会延迟几分钟到几十分钟，属于平台行为。所以设了早晚两次并且幂等，不会漏签。

**会不会跑一阵就停？**
GitHub 规定仓库 60 天没活动会停用定时任务。本仓库每月有一次保活提交，签到成功也会留记录，正常使用不会停。

**提示“获取成长信息失败”？**
多数是参数不全或已过期。先用 probe 模式确认凭证，再决定是否重抓。

**上游更新了怎么办？**
不用手动管。每周一会自动合并；万一冲突，机器人会开一个 Issue 提醒你点 **Sync fork**。

**这个方案能签到淘宝 / 京东 / 拼多多吗？**
不能。它们没有网页签到入口，接口需要 App 级签名和设备指纹，云端裸请求会被秒拦。那类只能靠安卓手机上的模拟点击方案。

---

## 🧩 和上游的差异

本仓库 fork 自 [Liu8Can/Quark_Auto_Check_In](https://github.com/Liu8Can/Quark_Auto_Check_In)，在此基础上补了这些：

- **失败可读**：异常会输出 GitHub Actions 注解，手机上直接看到失败原因，不用翻日志；
- **结果留痕**：每次运行生成 Summary 表格（状态、奖励、连签进度、总容量）；
- **推送通知**：Bark / Server酱 / PushPlus / Telegram 四选一或全开，默认每天都推一条结果；
- **凭证自检**：`--probe` 只查询不签到，抓完包可以先验一下再签；
- **自动跟上游**：每周一自动合并上游修复，冲突时开 Issue 提醒而不是悄悄失败；
- **文档重写**：抓包、排障、退出码按“照做就行”的顺序重排。

文件分工（为什么有两个入口）：

| 文件 | 角色 |
| --- | --- |
| `checkIn_Quark.py` | 上游原版，处理参数解析与签到请求，**保持原样不改** |
| `quark_signin.py` | 本仓库新增的外壳：多账号循环、结果表格、失败注解、推送、`--probe` |
| `.github/workflows/quark_signin.yml` | 定时任务本体，调用 `quark_signin.py` |

新增功能全部放在 `quark_signin.py` 里，不碰上游文件，所以每周自动同步上游时几乎不会冲突。

---

## ⚠️ 注意事项

- 本项目仅供学习交流，账号风险自负，建议只签自己的号、每天只签一次。
- `kps`、`sign`、`vcode` 和完整抓包 URL 都等同于账号凭证，**不要**贴到 Issue、聊天或截图里，只放进 Secret。
- 夸克接口随时可能变，出现集中失效时先看 Issues。
- 本项目沿用 MIT License，复制分发请保留原作者版权声明。

## 🙏 致谢

上游作者 [Liu8Can](https://github.com/Liu8Can)，以及上游贡献者 [@Spectrollay](https://github.com/Spectrollay)、[@haozihong](https://github.com/haozihong)、[@HSSkyBoy](https://github.com/HSSkyBoy)。签到功能最初来自 [BNDou/Auto_Check_In](https://github.com/BNDou/Auto_Check_In)。
