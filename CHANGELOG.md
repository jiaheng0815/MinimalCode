# 更新日志

## 1.14.0 - 2026-12-26

### 移除

- 这是 1.x 系列首次包含破坏兼容的移除项：下列 CLI 参数、公开包、协议与预设不再存在；引用已移除协议或预设的 `settings.json` 会被校验拒绝。
- 移除本地网页界面：`--web`、`--web-host`、`--web-port` 与 `minimalcode/webui/` 包（含 `webui/assets/*` 与 `tests/test_webui.py`）。终端行为不受影响。
- 移除 `deepseek_web` 协议：删除 `deepseek-web` 预设、`provider/deepseek_web.py`、随包的 proof-of-work wasm、可选依赖 `minimalcode[deepseek-web]` 与相关测试；支持的协议只剩 `openai_chat`、`openai_responses`、`anthropic_messages`。

### 新增

- 联网工具改为顶层 `web_tools` 配置，像模型选择一样用 `provider` / `providers` 管理厂商；新增 DeepSeek、Tavily、Brave、Serper、Exa、Bocha、Jina、SearXNG 适配器与 `generic` REST 契约，`auto` 优先选择可用的 DeepSeek 再回退到其它配置了 Key 的厂商。
- DeepSeek 聊天接入点 + DeepSeek 搜索自动使用服务端免费 `deepseek_web_search` / `deepseek_read_url`；其它聊天接入点使用 DeepSeek 搜索改走按成功请求计费的独立 Search/Fetch API，选择其它厂商则走对应适配器。
- 模型 ID 可自动映射到对应供应商：`--model`、`config set-model` 和交互式 `/model <模型>` 使用同一套规则；未知网关模型仍保留在当前供应商。
- 上下文窗口会按模型自动解析，并在模型变化时重新计算。
- 新增 `llama` 与 `basalt` 本地预设：`llama` 使用 llama.cpp 的 `/v1/responses`（窗口 262144），`basalt` 使用 Responses（窗口 524288）并自带 `vision`（`Qwen4-35B-A3B-Basalt`）；两者都是 `thinking: xhigh` 的免密钥接入点。
- 终端交互编辑器新增最多 500 条（每条 20000 字符）的持久多行历史 `<home>/history.jsonl`、`Tab` / `Shift+Tab` 斜杠命令补全与循环、逻辑行上下移动，以及 `Delete`、`Ctrl+Left/Right`、`Ctrl+A/E/B/F`、`Ctrl+U/K/W`、`Ctrl+L` 等常用编辑键。
- Computer Use 新增 `wait` 无障碍轮询动作和按 `element_index` 滚动；观察结果暴露原窗口尺寸与缩放比例，视觉识别统一换算回原窗口坐标，修复宽窗口截图缩小后的点击偏移。

### 变更

- `web_tools` 不再挂在内置供应商预设里；旧的 `providers.<name>.web_tools` 块仍会被路由层兼容读取，但 `init` / `config show` 只写顶层配置。
- `deepseek` 与 `deepseek-anthropic` 预设的 `server_tools.enabled` 默认改为 `true`（`web_search` / `read_url` 单独可关），旧的「服务端工具是错误路径」启动提示已静默。
- 顶层 `thinking` 默认值由 `high` 改为 `max`；`ninfer` / `llama` / `basalt` 预设仍以 `thinking: xhigh` 覆盖，显式 `--thinking` 和交互式 `/effort` 继续优先。
- 默认配置拆分并移出项目包：`defaults.json` 只保留核心设置，39 个供应商预设移到 `models.json`，联网厂商移到 `search.json`；项目包内不再包含任何配置 JSON，`minimalcode init` 会把这三份可编辑文件写到配置目录（`~/.MinimalCode/`），`settings.json` 模板不再复制这些内容。
- 许可证从 Apache License 2.0 改为自定义的 MinimalCode Open License 1.0（MCOL-1.0，SPDX `LicenseRef-MinimalCode-1.0`，非 OSI 认证），自 1.14.0 起生效；1.0.0–1.13.0 仍为 Apache-2.0。许可拆分并重构：
  - 第 4 条把署名、标注修改、附许可证与 NOTICE 写成**授权条件**：任一条件不满足，该次分发即在授权之外，许可自动终止，无需通知与等待期；
  - 第 9 条区分可补救与不可补救：首次一般遗漏可在知情后 30 天内补救并书面通知（效力追溯）；故意删除或隐藏声明、修改版冒充原版、知情后继续分发、重复违反属于严重违约，只能书面同意恢复；
  - 新增第 10 条救济（停止侵害与下架、删除/召回、实际损失或侵权获利或合理许可费/法定赔偿、律师费与公证费等合理开支）；
  - 第 7、8 条按中国法收敛免责范围，故意、重大过失、人身损害等法定责任不排除；第 12 条增加可分割与不弃权；
  - 第 5 条改为不背书条款（不得暗示官方认可、不得虚假表示来源），按反不正当竞争与虚假宣传处理，不设商标许可；
  - 第 6 条与新增 `CLA.md` 补强权利链：贡献者保留版权，官方仓库只接收签署 CLA 的贡献，CLA 授予分发权与书面维权授权；
  - 新增第 11、13、14 条：中国法管辖、书面通知、版本适用（旧版本仍按 Apache-2.0）；
  - 运行工具、供应商服务、命令执行与输出归属移入 `TERMS.md`，`LICENSE` 只管复制、修改与分发；新增 `NOTICE`、CycloneDX 1.5 SBOM（`scripts/sbom.py`）并在 1.14.0 起随 release 发布。

### 修复

- Responses 输入中的 system/user/assistant 消息现在都显式携带 `type: "message"`，修复 llama.cpp 多轮对话返回 `Cannot determine type of 'item'` 的 400 错误。
- 联网适配器统一补全分页/结果/页面内容的类型检查、超长截断、URL 去重与计分排序；没有 Fetch API 的 Brave / Bocha / SearXNG 提供有界直连抓取回退。
- `fetch_model_context()` 的远端模型元数据查询在整个请求链路上共用一个截止时间，并拒绝非有限超时；慢端点不再拖延模型切换或测试。
- MCP：`mcp.server` 单数键现在会被归一化为 `mcp.servers`（旧手写配置不再静默忽略服务器）；Windows 下 `npx` / `uvx` / `open-computer-use` 等 `.cmd` 包装命令通过 `PATH`/`PATHEXT` 解析后启动；`inherit_env: true` 真正传递父进程环境变量。

### 配置

- 新增可选的 `context_window` / `context_window_auto` 标记；显式窗口优先，自动值可在后续换模型时更新。`config add-provider` 和 `config set-model` 新增 `--context-window`。
- `config add-provider --context-window N` 可以不带 `--model` 单独固定窗口；只有同时给出 `--model` 时才写入 `context_window_model`。
- 配置目录新增可编辑的 `defaults.json`（核心设置）、`models.json`（`providers`）与 `search.json`（`web_tools`）；启动时先使用 `minimalcode/builtin_defaults.py` 的内置兜底，再用配置目录中的这三份 JSON 覆盖，最后合并 `settings.json`。缺失的默认文件会回落到内置兜底，首次正常运行会在 `settings.json` 不存在时自动生成最小模板并补齐缺失的默认文件；已存在的文件若无法读取、不是合法 JSON 或顶层不是对象则明确报错。旧配置无需迁移。

### 测试

- 新增模型家族推断、上下文目录、远端元数据解析、自动供应商持久化、顶层 `web_tools` 路由与付费/免费分流、Tavily/Brave/Serper/Exa/SearXNG/Bocha 适配器、终端输入历史/补全与编辑键、Computer Use 等待/元素滚动/缩放坐标、`search.json`/`models.json` 拆分与 MCP 修复（别名、命令解析、`inherit_env`）及命令行回归测试。

## 1.13.0 - 2026-12-03

把默认 Agent 提示词收敛为执行契约，并针对 Windows Computer Use 的热路径做了系统性性能优化。

### 变更

- 默认系统提示词移除人格化内容，只保留执行循环、工具选择、重试边界、验证、安全和输出规则；估算从 957 tokens 降到 577 tokens。
- Computer Use 的动作后刷新默认只获取无障碍树，不再抓取、编码或哈希截图。需要截图时显式传 `screenshot: true`，需要视觉识别时传 `vision: true`。
- `computer_use.settle_ms` 默认值从 180 ms 降到 80 ms；已有显式配置不变。

### 性能

- PowerShell UI Automation 改为持久工作进程，观察产生的元素句柄在同一后端生命周期内复用；本机热请求固定开销从约 245 ms 降到约 14 ms。
- 鼠标移动、点击和滚轮使用虚拟桌面绝对坐标，并将移动与按钮事件合并到单个 `SendInput` 批次。
- 窗口已在前台时跳过重复激活；拖拽合并为有界路径批次，不再逐步休眠。
- 快捷键解析增加 128 项有界缓存，Unicode 文本继续批量发送。

### 新增

- `computer` 新增 `move` 动作，可移动鼠标或悬停而不点击。
- `computer` 新增可选 `screenshot` 参数，可独立于视觉模型请求本地截图。

### 测试

- 新增执行优先提示词长度与去人格化测试、持久 UIA 进程复用、绝对坐标单批点击、前台快速路径、轻量刷新、显式截图和 `move` 路由测试。
- 真实 Windows GUI 冒烟测试验证鼠标移动、点击、Unicode 输入、`Return`、`Tab`、`Space`、拖拽和滚轮，完整链路约 0.53 秒。

## 1.12.0 - 2026-12-03

新增 Windows Computer Use：Agent 可以观察真实应用窗口，把实时截图交给视觉模型识别，并结合 UI Automation 无障碍树执行点击、文本输入、快捷键、滚动、拖拽和控件赋值。

### 新增

- 顶层配置 `computer_use`，默认关闭；支持 `vision`、动作后等待时间、观察令牌有效期、无障碍树深度/节点/字符上限、截图缩放宽度和进程名白名单。
- `computer` 工具支持 `open_url`、`list`、`observe`、`activate`、`click`、`type`、`key`、`scroll`、`drag`、`set_value`。每次观察返回带 TTL 的一次性 `observation_id`；输入动作消费该令牌，并在动作后自动刷新 UIA 状态。
- Windows 原生后端使用 Win32 窗口枚举、`PrintWindow`/GDI 截图、Unicode/虚拟键 `SendInput` 和系统 PowerShell UI Automation。没有新增 Python 运行时依赖。
- 截图直接发送给当前供应商的 `vision` 客户端并返回识别文本，不把 base64 图片放进模型上下文；相同截图和问题复用最多 16 条成功识别缓存。动作后的自动刷新默认只取无障碍信息，显式 `vision=true` 才增加视觉请求。
- 新公开包 `minimalcode.computer_use` 与 `minimalcode.tools.COMPUTER_SCHEMA`；wheel 包含静态 `windows_uia.ps1` 辅助脚本。

### 安全

- `computer` 不进入 `--read-only`，启用后仍需被 `tools.allow` 放行；非 Windows 平台启用配置会明确报错。
- `subagent` 子进程不会获得 `computer`，避免多个 Agent 同时控制鼠标和键盘。
- 终端、命令提示符、PowerShell、文件资源管理器、Windows 安全/隐私设置、密码管理器、屏幕覆盖层、ChatGPT/Codex UI 和登录/凭据窗口被排除。
- Windows/Meta 键、`Alt+F4`、`Ctrl+Shift+Esc`、`Ctrl+Alt+Delete` 被拒绝；文本输入拒绝控制字符，控制键必须显式使用 `key`。
- 删除数据、提交表单或消息、上传文件、安装软件、修改权限等外部可见动作仍要求用户在执行时明确确认。

### 测试

- 新增 Computer Use 配置、工具 schema、只读和 allowlist 门禁、窗口/应用白名单、观察令牌过期、动作后刷新、视觉缓存、按需视觉调用、焦点检查、控制字符、系统快捷键和 Agent 工具循环回归测试。
- 在真实 Windows Paint 窗口上验证了截图、UIA 树、元素 Invoke、坐标点击、Unicode 输入与快捷键重新观察链路。

### 变更

- 版本号升级到 1.12.0。现有配置无需修改；`computer_use.enabled` 未显式设为 `true` 时不会出现新工具。

## 1.11.3 - 2026-11-27

完整审计 Agent 的输入、协议、会话、工具循环与网页运行时边界，并修复发布 1.11.2 后仍存在的稳定性、安全性与多行输入问题。

### 修复

- 网页输入框显式插入修饰键 Enter 的换行：`Ctrl+Enter`、`Cmd+Enter`、`Alt+Enter` 不再依赖各浏览器对 textarea 的默认行为；普通 Enter 继续提交，多行剪贴板粘贴仍由原生 textarea 完整处理。
- 网页移动端输入区保留覆盖安全区的底部边距，390px 宽度下所有开关和操作按钮同排显示，320px 下按行稳定换行且不再裁切发送键。小屏设置页改为纵向字段布局，避免标签被压成逐字竖排。
- 网页服务绑定非回环地址时自动生成 API 令牌，所有 `/api/*` 路由都要求 `X-MinimalCode-Token`；静态页面仍可公开加载。令牌只在启动时打印一次，页面从 URL fragment 读取后立即从地址栏移除并只保留在内存中。并发请求固定上限为 16，超过时直接返回 503，避免未认证连接创建无限处理线程。
- 配置、会话、网页请求、MCP 消息、媒体响应与供应商 JSON 现在统一处理超深嵌套和超长整数产生的 `RecursionError` / `ValueError`。损坏数据会转成 `ConfigError`、`ToolError`、`MCPError`、`ProviderError`、HTTP 400，或被安全跳过，不会终止 Agent 主进程。
- Responses 流式与非流式回退保留标题、用量、引用、服务端工具块和推理文本；Anthropic 回放会把 read-link 的服务端块与保留的原始块合并，不再因原始 `provider_content` 完整而丢掉网页签名。
- 损坏或中断的工具历史会规范函数名、参数、调用 ID 与结果配对；非对象函数、重复 ID、孤立结果和超深 JSON 参数都会自愈或以工具错误返回。Chat、Responses 与 Messages 三种协议都能继续下一轮。
- 会话列表和后续 `load()` 对 provider/model/workspace 采用同一套有效元数据规则，并扫描完整标题位置；后续损坏 `meta` 不再覆盖有效值。网页删除会话严格限定在当前工作区。
- 网页切换 provider/model/thinking 时先构建候选运行时，再原子替换；构建、校验、写盘或 Agent 初始化失败会回滚 provider/model/开关，并关闭候选 HTTP client、provider 与 MCP 子进程。
- 自定义 API 的环回地址判定改为解析主机名，`localhost.evil.com` 或带 `//localhost` 查询串的远程 URL 不再被误认为本地免密钥端点。
- 配置额外校验 provider 协议、`safety_check.level`、`reminder.platform` 和 `latest_reminder` 类型；`folders.json` 的损坏 assignment、会话中的非对象字段与 MCP 重放块不会再中断侧边栏或下一轮请求。
- 终端编辑器会把提示符裁剪到终端宽度，极小窗口下光标仍保持在可视范围内；长文本自动换行与逻辑换行后的退格仍可返回上一行。

### 测试

- 新增配置、会话、HTTP、MCP、Chat/Responses/Messages、DeepSeek 服务端工具、网页运行时资源回收、输入组合与极小终端的回归测试。
- 测试环境清空宿主 `ANTHROPIC_API_KEY`，避免“缺少凭据”用例意外调用开发者真实账号。

### 变更

- 版本号升级到 1.11.3。没有删除公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema；所有修复都兼容 1.11.x 已有配置与会话。

## 1.11.2 - 2026-11-21

修复 1.11.1 多行输入编辑器中的 Ctrl+Enter 与剪贴板多行粘贴回归。

### 修复

- 原始终端读取器此前把 `CR`（普通 Enter）和 `LF`（Ctrl+Enter 或粘贴换行）都当成提交。现在 `CR` 提交，`LF` 插入换行；队列中仍有粘贴内容时，`CR` 也作为粘贴换行处理。
- 识别常见终端发送的 Ctrl+Enter / Shift+Enter 修饰键序列（CSI-u 与 modifyOtherKeys），并在 Windows 控制台按住的 Ctrl / Shift 修饰键无法进入字符流时直接检测按键状态。
- 无括号粘贴标记的多行文本会继续留在同一消息中；`CRLF` 作为一个换行消费，不会生成空行。
- 新增回归测试：LF、修饰键序列、Windows 修饰键、普通 Enter、有后续粘贴内容的 Enter、CRLF 合并和完整多行编辑循环。

### 变更

- 版本号升级到 1.11.2。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- 文档补充终端中 `Enter` 提交、`Ctrl+Enter` 插入换行以及多行粘贴的当前行为。

## 1.11.1 - 2026-11-21

修复 DeepSeek 联网工具在 Agent 工具循环中不可用、长文本退格不能跨行的问题，并恢复命令行显式配置的沙箱开关。

### 修复

- DeepSeek 的 `deepseek_web_search` / `deepseek_read_url` 是 Chatbot 会话工具，而 MinimalCode 始终发送客户端函数工具。1.9.0 至 1.11.0 让服务端工具优先，并在两者同时配置时隐藏 `web_search` / `web_fetch`，导致 Agent 的联网工具无法正常调用。现在只要完整的 `web_tools` 块已启用，就使用 Agent 专用的独立 Search/Fetch 路径；即使旧 `settings.json` 同时写着 `server_tools.enabled: true` 也不会再退回错误路径。
- `deepseek` 与 `deepseek-anthropic` 预设恢复完整的 `web_tools` 块并默认启用，同时把 `server_tools.enabled` 默认改为 `false`。独立 Search/Fetch 按成功请求计费，不再宣称这条路径免费。
- 启动提示改为只对「关闭 `web_tools`、仍启用 `server_tools`」的 Agent 配置给出一条可操作说明；默认配置与正常本地路径保持静默。
- 交互式终端改用内置的多行输入缓冲区渲染长行。退格删到自动换行处或逻辑换行处时，会回到上一行末尾继续删除；CJK 宽字符、括号粘贴和最多一个终端高度的可视窗口都在同一套布局中处理。非 TTY 输入和测试仍走原有的逐行读取路径。
- `--sandbox` 的默认值恢复为 `None`：命令行没有指定开关时保留 `settings.json` 里的 `sandbox.enabled: true`；显式 `--sandbox` / `--no-sandbox` 仍然覆盖配置。

### 变更

- 版本号升级到 1.11.1。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- 新增回归测试：默认配置必须暴露 `web_search` / `web_fetch`；服务端工具与已启用的独立 API 同时存在时，服务端声明必须为空；终端长行退格必须跨过可视换行与逻辑换行；缺省 CLI 开关不得覆盖配置中的沙箱值。
- 文档：`README.md`、`docs/configuration.md`、`docs/architecture.md` 与 `docs/compatibility.md` 同步 Agent 与服务端 Chatbot 工具的边界，并记录新的终端编辑行为。

## 1.11.0 - 2026-11-21

新增本地服务预设 `ninfer`（免密钥、`localhost:8080`、262k 上下文、默认 `xhigh` 推理强度），并让任意供应商都能固定自己的默认推理强度。

### 新增

- 供应商预设 `ninfer`：`protocol: openai_chat`、`base_url: http://localhost:8080/v1`、`require_api_key: false`、`context_window: 262144`、`thinking: xhigh`。和其它本地预设一样不猜模型 ID，用 `/model ninfer/<模型>` 或 `-m` 指定；`base_url` 指向环回地址，因此自动忽略系统代理。
- 配置键 `providers.<name>.thinking`：为单个接入点固定默认推理强度，取 `EFFORT_LEVELS` 之一，大小写不敏感。优先级为 `--thinking` / `/effort` → `providers.<name>.thinking` → 顶层 `thinking`，显式参数永远优先；没写这个键的供应商行为不变。
- 校验：`providers.<name>.thinking` 取值非法时在解析该供应商时报错，消息里带文件名与键名，而不是发出一个供应商不认识的强度。

### 变更

- `create_provider()` 的推理强度解析多了一层：显式参数 → 供应商配置 → 全局设置。
- 版本号升级到 1.11.0。新增配置键 `providers.<name>.thinking`，内置预设数从 37 增至 38（本地服务 4 个）。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- 文档：`README.md` 更新当前版本、预设表与本地服务说明、`/model` 示例与 1.10.1 → 1.11.0 升级说明；`docs/configuration.md` 的 provider 字段表补 `thinking`，预设表补 `ninfer` 与优先级说明；`docs/compatibility.md` 记录新增键与预设。

## 1.10.1 - 2026-11-21

默认配置里不再出现任何按次计费的联网端点：`deepseek` 与 `deepseek-anthropic` 预设的 `web_tools`（独立 Search/Fetch API，5 元/千次成功请求）整块移除，免费的服务端工具 `server_tools` 保持开启。

### 变更

- `defaults.json` 删除两个 DeepSeek 预设的 `web_tools` 块（`base_url`、`search_path`、`fetch_path`、`timeout_seconds`、`default_count`、`max_count`、`max_content_chars`、`default_need_content`、`min_rerank_score`、`headers` 一并移除）。`minimalcode init` 与 `config show` 因此不再写出或显示 `https://api.deepseek.com/v1/tools`、`search`、`fetch` 这些付费端口。
- 联网只有一条默认路径：`server_tools.enabled: true` 声明 `deepseek_web_search` / `deepseek_read_url`，搜索与抓取都在 DeepSeek 服务端完成，只计模型 token，没有按次费用。
- `web_tools` 配置键本身保留（没有删除公开配置键），只是不再有任何预设提供它。确实需要独立 Search/Fetch API 时，手动写完整块并设 `enabled: true`，同时把 `server_tools.enabled` 设成 `false`；缺任何一个键都会被 `ProviderWebClient` 明确拒绝，不会静默半启用。
- 已有的 `settings.json` 里如果还留着这段（`minimalcode init` 曾经写入完整模板），删掉整个 `web_tools` 块即可。`enabled: false` 的残留块不会发出任何请求、不产生费用，只是让文件看起来还有付费端点；启动提示（`migration_notice`）只在 `enabled: true` 且 `server_tools` 未开启时出现。
- 修复 1.10.0 引入的一处预设残缺：`deepseek-anthropic.web_tools` 在删除重复 `base_url` 时连带丢掉了 `search_path`，若把该块打开会因缺少路径被拒绝。该块现已随付费端点一起移除。
- 版本号升级到 1.10.1。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema；对已存在的配置文件行为不变（`enabled` 本来就是 `false`）。
- 文档：`README.md` 的配置示例去掉 `web_tools`，联网与工具两处改成「唯一免费路径 + 手动可选付费 fallback」；`docs/configuration.md` 同步 Web tools 与 provider 表说明；`docs/compatibility.md` 记录默认模板不再包含付费端点。

## 1.10.0 - 2026-11-21

一个会话只用一个聊天接入点，但配置里其余的接入点不再闲着：OCR、语音识别、朗读与独立的 Search/Fetch API 可以由另一个 DeepSeek 接入点执行。同时新增自定义接入点，并让 Chat 协议把工具循环里的思考带进下一轮请求。

### 新增

- 多家 API 同时使用：新增 `deepseek.feature_source(settings, active)`，在配置里找出提供 DeepSeek 专属能力的接入点（当前供应商是 DeepSeek API 时就是它自己，否则按 `deepseek` → `deepseek-anthropic` → 其它供应商名的顺序，跳过 `${VAR}` 未展开或缺少必需 Key 的块）。OCR、语音识别、朗读与独立 Search/Fetch API 由这个接入点的地址与 Key 执行，所以当前对话换成 OpenAI、Ollama 或自定义网关时这些工具仍然在；服务端工具、文档、内容安全、会话标题写在聊天请求里，仍然要求当前接入点本身是 `api.deepseek.com`。`features()` 因此拆成 `available`（有 DeepSeek 接入点）与 `active`（当前对话在它上面），并新增 `provider` 与 `active_reason`。CLI（启动、`/model` 切换）与网页端共用同一套判定。
- 自定义 API：新增 `minimalcode config add-provider <name> --base-url URL [--protocol P] [--model M] [--api-key-env VAR|--api-key KEY]`，以及网页端「模型设置 → API 厂家 → 自定义 API…」（名称 + 接入地址 + 格式 + 模型 + Key）。两者都只新增 `providers.<name>`，内置预设不被覆盖，名称按 `[A-Za-z0-9][A-Za-z0-9._-]{0,31}` 校验，重复即报错。网页端自定义 API 对远程接入点要求 Key，`127.0.0.1` / `localhost` 可留空并写入 `require_api_key: false`；CLI `config add-provider` 不自动写入该键，无密钥端点需手写 `require_api_key: false`（网页端已在 1.14.0 移除）。网页端 `POST /api/settings` 新增 `custom`、`name`、`base_url` 三个字段。
- 思考进入上下文：Chat 协议现在把本轮推理累积到 `ProviderReply.reasoning`，带 `tool_calls` 的助手消息以 `reasoning_content` 存进会话并在下一次请求回传（DeepSeek 的要求）；没有工具调用的回答仍然不保留，`_chat_messages` 也会把旧会话里残留的 `reasoning_content` 从已结束的回答上摘掉。Anthropic Messages 的 `signature` 回传逻辑不变。
- 网页：厂家下拉框标出可提供 DeepSeek 能力的接入点，末尾新增「自定义 API…」；设置面板多出名称与接入地址两个输入框，保存前在服务端校验。

### 修复

- CLI：`/model`（含切换 provider）与 `/new` 重建 `ToolRuntime` 时补上 `server_tools`。此前只有启动路径传了这个参数，切换后 dispatch 层「server tool 已覆盖」的拒绝失效，恢复的旧会话或模型误调会让本地 `web_search` 真的去调按次计费的 Search API。
- 网页端「联网搜索」开关只认 server tools：配置里 `server_tools.enabled: false` 而 `web_tools.enabled: true` 时按钮被隐藏，硬要打开还会报 `web search is not available here`——明明独立 Search API 可用。现在按 `_web_path()` / `web_search_available` 判定，`server` 或 `local` 任一可用即可显示并打开按钮。
- `webui/runtime.py` 的 `_apply_switches()` 里 `set_server_tools` / `set_safety_level` 被整段重复调用，开关实际执行了两遍。
- `_require_media()` 同时检查能力开关与客户端：文档的 `file_id` 要写进聊天请求，所以当前接入点不是 DeepSeek API 时上传会被拒绝并说明原因，不会把 `file_id` 发给一个不认识它的端点。
- 网页：`_apply_switches()` 在 `_build()` 里会改动旧 agent 的工具列表，切换失败时那份已回滚的配置仍留在运行中的 agent 上；现在只对当前的 provider 刷新工具。切到非 DeepSeek 接入点时会清掉记住的「内容安全」开关，避免页面上显示一个请求里并不存在的审核。
- `defaults.json` 里 `deepseek-anthropic` 的 `web_tools` 重复写了一次 `base_url`（JSON 后者覆盖前者，静态检查看不出来），已去掉重复键。

### 变更

- 网页端能力展示改为按 `active` / `available` 分开：内容安全与附件只在当前接入点是 DeepSeek API 时出现，OCR、语音、朗读只看有没有可用的 DeepSeek 接入点；「联网搜索」的服务端路径只看 `active`，独立 Search API 路径只看 `available`。
- 网页：`_require_media()` 也接受另一个 DeepSeek 接入点的媒体客户端；`_build()` 从 `feature_source()` 取 media 客户端，vision 仍跟随聊天接入点。
- 版本号升级到 1.10.0。新增 CLI 子命令 `config add-provider`，新增公开函数 `deepseek.feature_source()` 与 `config.valid_provider_name()`，`ProviderReply` 新增 `reasoning` 字段。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- 文档：`README.md` 的当前版本从 1.8.1 补到 1.10.0（1.9.0 发布时漏了），并补网页界面的自定义 API、多家 API 同时使用、Chat 的推理回传、工具表里的媒体来源与 1.9.0 → 1.10.0 升级说明；`docs/configuration.md` 补 `Custom endpoints`、`Which provider supplies the DeepSeek feature set`、`require_api_key` 与推理回传；`docs/architecture.md` 补 `feature_source()`、能力分流、`_require_media()` 与 `types.py`/`chat.py` 的 reasoning；`docs/compatibility.md` 把适用范围更新到 1.10.0，并记录新公开名字、`reasoning_content` 与自定义接入点的行为变化。

## 1.9.0 - 2026-11-20

网页端接上 DeepSeek 官方 API 的整套 Chatbot 能力：联网搜索、深度思考搜索、阅读链接、文件解析、内容安全、语音输入与朗读、OCR，并且只在 `api.deepseek.com` 上可用——DeepSeek 网页版协议同样不行。

### 新增

- 联网工具（服务端工具）：provider 预设里新增 `server_tools`（`enabled`、`web_search`、`read_url`），声明后由服务端执行，客户端不跑工具。三个协议都按各自格式声明：Chat 与 Responses 用 `{"type": "deepseek_web_search"}`，Messages 额外带 `name`。关闭思考是联网搜索，开启思考即深度思考搜索（`search` / `open_page` / `find_in_page`），`deepseek_read_url` 负责阅读用户消息里的链接。
- 响应块解析：新增 `minimalcode/provider/server_tools.py`，把三个协议的 `server_tool_use`、`web_search_tool_result`、`web_fetch_tool_result`、`server_tool_calls`、`web_search_call`、`url_citation` 归一成同一种块（`kind`、`action`、`sources`、`page`、`error`、`signature`），`ProviderReply` 新增 `server_tools` 与 `citations`。流式时按 `server_tool_event`、`content_block_start`、`response.output_item.*` 逐步上报，页面按调用 id 合并成一张卡片。
- 多轮还原：只有 `read_link` 会被回传——网页正文加密在 `signature` 里，丢掉它下一轮就想不起这个网页。Chat 用 `server_tool_calls`，Messages 用 `server_tool_use` + `web_fetch_tool_result`，Responses 用 `web_search_call` item。
- 网页：输入框新增「联网搜索」「内容安全」开关，`POST /api/web-search`、`POST /api/safety` 立即作用到当前 provider；联网关闭时不声明服务端工具，`complete()`（摘要、压缩）永不联网。
- 网页：文件解析。`POST /api/attach`（原始字节 + `?name=`）走 Files API，返回的 `file_id` 排进下一条消息，输入框上方显示可移除的附件条；`POST /api/detach` 取消。
- 网页：`POST /api/ocr` 识别 PDF / Office / 图片里的文字并填进输入框，`POST /api/transcribe` 转写录音（前端用 `ScriptProcessor` 采 16 kHz 单声道并自己拼 16 位 PCM WAV，不引入任何前端依赖），`POST /api/speech` 把回答合成为语音播放。
- Messages 协议引用 `file_id` 时会带上 `anthropic-beta: files-api-2025-04-14`——此前 `deepseek-anthropic` 预设引用了文档却没带这个头，请求会被拒。
- `deepseek-anthropic` 预设补齐 `web_tools`、`media`、`server_tools`，与 `deepseek` 预设一致。

### 修复

- 网页：`_read_json` 只允许 1 MiB，无法上传文档或录音；上传路由改用独立的 `_read_upload()` 与各自的额度（文档 100 MiB、音频 8 MiB），并在超限时关闭连接，避免未读的请求体被当成下一个请求。
- 网页：`api.deepseek.com` 之外（含 `deepseek_web` 协议）不显示、也不接受这些开关，提示里直接给出原因；`set_server_tools()` 在非 DeepSeek 接入点上直接报错，而不是发一个注定 400 的请求。
- 会话：`server_tools` 与 `citations` 作为展示字段存进 transcript，`GET /api/history` 会带回它们，刷新后搜索卡片与来源列表不会消失；重放时它们不会进入请求体（Chat 由 `_chat_messages` 过滤）。

### 变更

- 版本号升级到 1.9.0。新增配置键 `providers.<name>.server_tools`（含 `enabled` / `web_search` / `read_url`，写错类型会报错并指出配置文件），新增网页路由 `/api/attach`、`/api/detach`、`/api/ocr`、`/api/transcribe`、`/api/speech`、`/api/web-search`、`/api/safety`，新增模块 `minimalcode/deepseek.py` 与 `minimalcode/provider/server_tools.py`。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。

## 1.8.1 - 2026-11-19

网页刷新的思考过程不会再消失，而且可以自由折叠/展开；同一轮审查里找到的会话、压缩与网页运行时缺陷一并修掉。

### 修复

- 网页：刷新后思考过程重新可见。`GET /api/history` 一直带着 `thinking`，但页面 `restoreThinking()` 无条件把推理体折叠起来——流式时看得见的整段推理，刷新后只剩一行「已思考（用时 N 秒）」，看上去就是丢了。现在恢复时沿用这台浏览器的偏好（默认展开，和流式时一致），标题右侧加了箭头提示可以展开，点击、`Enter`、空格都能折叠/展开，`aria-expanded` 随状态变化；折叠过一次之后，新页面与「正文开始后自动收起」都沿用同一偏好（`localStorage: minimalcode-thinking-collapsed`）。
- 网页：思考块的标题原来是纯 `div`，只有鼠标能点。现在补上 `role="button"`、`tabindex` 与 `:focus-visible` 样式，键盘同样能展开/折叠。
- 网页：`useFolder()` 优先用「上一次浏览到的目录」，手打进 `#folder-path` 的路径被丢掉，于是会切到一个没打算用的文件夹；现在输入框里的路径优先。
- 网页：刷新页面时正好有一轮在跑，`/api/state` 的 `busy` 会一直停在 `true`，发送按钮就永远灰着。现在启动后轮询到这一轮结束为止。
- 网页：隐私模式下 `localStorage` 会抛 `SecurityError`，而 `app` 初始化里的 `localStorage.getItem` 在 `boot()` 之前执行，一抛就整页白屏。主题、文件夹折叠、思考偏好的读写现在都走带兜底的 `storageGet` / `storageSet`。
- 网页（安全）：`Origin` 检查原来是「主机名是回环就放行」，本机别的端口上的页面（或一个被 XSS 的 localhost 页面）因此可以 `POST /api/chat`，在工作区里执行命令。现在要求 `Origin` 与 `Host` 的主机名**和端口**都一致。
- 网页：换 provider / 模型失败时（缺少 Key、`${VAR}` 未设置、预设不可达），`_reload_agent()` 先把旧客户端从 `self._clients` 摘下来再重建，失败后旧客户端既不会被关闭、也不会再被 `close()` 追踪；`apply_settings()` 那时也已经把 `provider_name` / `model` 改成新值，页面会显示一个实际没在用的 provider。现在先建后换，失败时回滚，旧的 provider / 客户端 / MCP 子进程照常收尾。
- 网页：`_require_idle()` 只检查锁、不持有锁，检查通过到真正改动之间可以插进一轮对话，`_reset()` 就会把正在跑的 provider 关掉。现在设置、会话、工作区改动与 `chat()` 共用一把 `_mutate` 闸门。
- 网页：`folders.json` 与 `thinking.json` 的「读—改—写」没有互斥，两个标签页（或一次删除撞上一个正在收尾的回合）会互相覆盖，`thinking.json` 甚至会把刚删掉的会话写回来。两个文档现在各自带锁。
- 网页：`open_session()` 只按会话 id 在全库查找，没有像 `sessions()` 那样按工作区过滤，于是能打开另一个工作区的记录；而侧边栏不列它，也删不掉它。
- 网页：`_write_delta` / `_write_thinking` 没有像活动行那样过 `strip_ansi`，provider 回显的终端颜色码会进到页面与 `thinking.json`。
- 会话：压缩重写只保留「meta + 压缩状态」，把写在文件头部的 `title` 事件一起丢了。之后 `sessions` 退回显示第一条提示，agent 还会再花钱要一个新标题。
- 会话：`set_title()` 在写入失败时仍然保留新标题（`return` 之后还有一段永远执行不到的 `self.messages.pop(); raise`），于是这个标题既没落盘也不会再重试。
- 会话：`append_event()` 在 `os.fstat` / `lseek` / `read` 探测行尾时抛错会漏掉文件描述符。
- Agent：`_repair_history()` 补完中断的工具调用后会改动消息列表，但 `last_prompt_tokens` / `_prompt_session_count` 还指向旧下标，`should_compact()` 因此会估错尾部，提前压缩或者干脆不压缩。
- Agent：压缩切点允许落在下标 1，把一条消息换成「摘要 + 确认」两条，历史反而变长；现在只在至少不增长时才接受。
- Agent：`_user_message()` 在消息写入会话之前就清空 `pending_attachments`，append 失败时 `file_id` 两头都没有了，重试的一轮会悄悄丢掉文档；现在消息落盘之后才清空队列。
- Agent：`switch_runtime()` 把 `provider.notify` 指向 `_activity`，而 `__init__` 指向 `_provider_notice`（同时通知桌宠）；切换模型之后重试提示不再送到 Clawd。

### 变更

- 版本号升级到 1.8.1。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- `webui/thinking.json` 的文档格式不变（仍是 `version: 1`），只是写入现在串行化；`folders.json` 同理。
- 已知限制（未在本版修改）：`--web-host 0.0.0.0` 时无法区分 DNS rebinding（`Host` 与 `Origin` 同为攻击者域名），只能靠端口暴露范围控制；`minimalcode sessions` 仍只读会话文件头部，`/model` 之后显示的 provider/model 是创建时那一个。

### 文档

- `README.md` 更新当前版本、网页界面一节（思考块默认展开、可折叠）与 1.8.0 → 1.8.1 升级说明；`docs/compatibility.md`、`docs/architecture.md`、`docs/configuration.md` 更新适用版本，`architecture.md` 补上 `runtime.py` 的 `_mutate` 闸门与两个文档锁。

### 测试

- 新增回归测试：压缩重写保留标题、标题写入失败时不覆盖旧标题（`test_session.py`）；压缩不让历史变长、切换 provider 保留重试钩子、附件不因写入失败丢失（`test_agent.py`）；别的回环端口被拒、刷新后思考默认展开且可切换、跨工作区会话不可打开、切换失败保留原 provider、一轮进行中不能改设置（`test_webui.py`）。

## 1.8.0 - 2026-11-20

网页界面：`minimalcode --web` 起一个本地聊天页面，页面上可以换 API 厂家、API 格式、模型，并选择本地文件夹作为 agent 的工作目录。

### 新增

- 新增 `minimalcode/webui/`：`runtime.py` 持有 `WebRuntime`（供应商/格式/模型/API Key 写入、工作目录切换、会话生命周期、单轮流式回合），`server.py` 是 `ThreadingHTTPServer` 路由与 SSE 分帧，`assets/` 是页面本身（一个 HTML、一个 CSS、一个 JS）。没有新增依赖，没有构建步骤，静态文件随 wheel 一起安装（`[tool.setuptools.package-data]` 里的 `webui/assets/*`）。
- 页面按 [deepseek-ai/chat-demo](https://github.com/deepseek-ai/chat-demo) 的界面实现：`theme.css` 的设计变量（`--dsw-alias-*`、`--dsw-specific-*`、浅色 `body` / 深色 `body[data-ds-dark-theme]`）、261px 侧边栏、文件夹 + 对话的两级会话列表、840px 消息列、用户气泡 22px 圆角、助手 Markdown、24px 圆角输入框与 34px 圆形发送按钮、380px 模态框与 760×500 设置对话框，连同中文文案（「今天有什么可以帮到你？」「内容由 AI 生成，请仔细甄别」「开启新对话」等）都照原项目来，没有另起一套视觉。
- 侧边栏可以重开历史会话：`GET /api/sessions` 列出本工作区的会话（标题、创建时间、所属文件夹），`POST /api/session` 载入记录并继续对话；换个厂家/格式/模型只换 provider，不清空历史（等同终端的 `/model`），并在会话里补一条 `meta` 事件记录新的 provider/model。
- 侧边栏改成「文件夹 / 对话」两级：`minimalcode/webui/library.py` 把文件夹与对话的归属记在 `<home>/webui/folders.json`（按工作区分桶、临时文件 + `os.replace` 落盘），JSONL 会话文件一个字节都不动，所以终端的 `--continue`、`sessions` 看到的仍是同一条路径。没归档的对话显示在「未分类」，折叠状态只存在浏览器 `localStorage`。接口：`POST /api/folder`（新建，带 `id` 时重命名）、`POST /api/folder/delete`（删除文件夹，里面的对话回到「未分类」）、`POST /api/session/folder`（把对话移入文件夹，`folder: null` 表示移出）。
- 新增删除对话：`POST /api/session/delete` 走 `SessionStore.delete`，只删除 `sessions/` 目录里的文件，其它路径一律 `ValueError` 拒绝；删掉的正是当前打开的对话时运行时一并重置（否则残留的 agent 会接着往已删除的文件追加）。侧边栏每个对话悬停显示「移入文件夹」「删除对话」两个按钮，文件夹标题悬停显示重命名与删除。
- 输入框里的「深度思考」开关对应 `POST /api/thinking`：关掉后 provider 以 `thinking: none` 重建，历史保留；它是内存状态，不写 `settings.json`。
- 新增 `--web`、`--web-host`（默认 `127.0.0.1`）、`--web-port`（默认 `8090`，`0` 表示随机端口）。`--web` 启动后不进入终端交互：`--provider`、`--model`、`--read-only`、`--sandbox-*`、`--no-session`、`--anthropic-env` 仍然生效，但只决定初始状态；与提示词、`--session`、`--continue` 组合会直接报错。
- 设置面板新增三项：**API 厂家**（`providers` 里的任意预设）、**API 格式**（`openai_chat` / `openai_responses` / `anthropic_messages` / `deepseek_web`，写成 `providers.<供应商>.protocol` 覆盖预设，`base_url` 不动）、**模型**（同时写全局 `model` 与该供应商的 `model`）。API Key 可选填，写入 `providers.<供应商>.api_key`；设置文件由 `_atomic_write` 落盘（0600），页面永远不回显已保存的 Key，只显示「已配置」。主题（浅色 / 深色 / 跟随系统）存在浏览器 `localStorage`，与终端配置无关。
- 设置写入是**增量**的：只写用户改动的那几个键，其它预设与 `${VAR}` 占位符保持原样；同时就地更新进程内的 `Settings` 映射而不是重新加载，因此命令行给的 `--sandbox` 等覆盖不会被一次模型切换悄悄丢掉。
- 新增工作目录选择器：`GET /api/browse?path=` 只返回子目录的名字与路径（不返回文件内容），Windows 在盘符根目录时额外列出其它盘；`POST /api/workspace` 校验目标是目录后切换工作区，并在新工作区开一个新会话，旧会话仍留在 `sessions/`。
- 新增 `GET /api/state`、`GET /api/history`、`GET /api/sessions`、`POST /api/session`、`POST /api/thinking`、`POST /api/settings`、`POST /api/workspace`、`POST /api/new`、`POST /api/chat`（SSE：`start` / `round` / `delta` / `thinking` / `activity` / `notice` / `done` / `error`）。一轮对话进行中，改设置、换工作区、切会话返回 409 而不是把运行时从正在运行的工具下面抽走。
- 网页按**模型请求**分段显示：`Agent.run` 每次向 provider 发请求前调用新钩子 `_begin_round()`（终端默认是空实现，CLI 输出不变），`WebAgent` 覆盖它发出 `round` 事件（带 `index`）。页面每段固定「思考 → 正文 → 工具」，轮与轮之间一条浅分隔线，所以工具循环不再把两轮的推理与正文堆成两大块、正文也不会再落进推理区；没有 `round` 事件时页面按「正文/工具之后又来的推理」自行分段兜底。
- 刷新页面不再丢掉思考：`minimalcode/webui/thinking.py` 把每轮推理连同用时记在 `<home>/webui/thinking.json`（按会话 id 分桶、按回答文本匹配、临时文件 + `os.replace` 落盘，JSONL 会话文件仍然一个字节都不动），`GET /api/history` 把它挂在对应的 assistant 消息上，页面重建时显示为可点开的「已思考（用时 N 秒）」，默认折叠。删除对话时一并清理，单个会话保留最近 200 轮。
- 收起边栏后可以再展开：`sider-toggle` 在 `.sider` 内部，收起时 `hidden` 把它一起藏掉了，只能刷新页面（刷新会重置 `siderHidden`）才恢复。现在收起由 `setSiderHidden()` 统一改状态，宽屏折叠时 `.main` 里的 `mobile-menu` 按钮（本来只给窄屏抽屉用）浮到左上角当展开入口，`.view-header` 让出同样的 56px；窄屏点击它会先恢复 `hidden` 再开抽屉，所以从宽屏折叠过的窗口缩窄也打得开。
- 修掉上面这次改动引入的白屏：编辑时 `openDrawer()` 被截断，`closeDrawer` / `setSiderHidden` 变成声明在 `openDrawer` 内部的局部函数。脚本仍然能通过语法检查，但 `bindEvents` 里 `dom.siderMask.addEventListener("click", closeDrawer)` 要读取顶层 `closeDrawer`，抛 `ReferenceError` 后 `boot()` 在 `loadState()` 之前中断，整个页面只剩空壳。现在三个函数各自独立声明；并补上窄屏抽屉一直缺失的 `.sider.sider-open { transform: translateX(0) }`（没有这条规则，`openDrawer()` 加的类不起作用，点汉堡按钮也开不出来）。
- 新增回归测试：`test_page_script_declares_its_functions_at_top_level` 用一个能区分正则字面量与除号的扫描器算花括号深度，要求 `app.js` 里每个 `function` 声明都在顶层且整体括号平衡——`node --check` 看不出这类“语法合法但作用域错了”的破坏。

### 变更

- 版本号升级到 1.8.0。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- `WebAgent` 继承 `Agent`，只覆盖五个显示钩子（`_begin_round`、`_write_delta`、`_write_thinking`、`_activity`、`_provider_notice`）：工具循环、压缩、用量统计仍是终端那份代码，且终端转义序列不会流到浏览器。`strip_ansi` 在活动与重试提示上生效。
- 服务端只绑定回环地址，并校验 `Host` 与 `Origin`（同源或回环才放行），因为页面能驱动一个会执行命令的工具循环；确实需要跨机访问时用 `--web-host 0.0.0.0`。
- `minimalcode.webui` 的 `__all__` 只导出 `serve` 与 `create_server`；`WebRuntime`、`WebAgent`、`browse_directories` 从 `minimalcode.webui.runtime` 导入。
- `README.md` 补齐 1.7.0 与 1.8.0 两版内容：特性里加文件与语音、搜索质量、会话标题与元信息、网页界面；新增「网页界面」与「桌宠集成（Clawd on Desk）」两节，以及 1.6.0 → 1.7.0、1.7.0 → 1.8.0 两段升级说明；CLI 参考补 `--attach`、`--web`、`--web-host`、`--web-port`，管理命令补 `minimalcode clawd`，交互命令补 `/attach`、`/listen`、`/say`，工具表补 `ocr`、`transcribe`、`speech`，项目结构补 `webui/`、`media.py`、`clawd.py`、`reminder.py`、`subagent.py`。
- `docs/configuration.md` 新增 Media tools 与 Clawd on Desk 两章（含每个配置键与默认值）；`docs/architecture.md` 增加 `webui/` 模块职责与 HTTP 路由表、`clawd.py` 一行，并修好一段被截断的侧边栏说明；`docs/compatibility.md` 把适用范围更新到 1.8.0，补上 1.7.0 与 1.8.0 的兼容说明，并删掉重复的 1.5.0 标题。
- `AGENTS.md` 把 `webui` 加进「`__init__.py` 只做 `__all__` 再导出」的包列表，并写明网页资源作为 package data 随 wheel 安装、运行时不依赖仓库里的文件。

## 1.7.0 - 2026-11-17

DeepSeek 工具 API 全面接入：OCR、语音识别、语音合成、文件解析、会话标题、用户元信息标记、内容安全与联网工具，并重做了搜索结果的排序与去重。

### 新增

- 新增 `minimalcode/media.py`：一个 `ProviderMediaClient` 复用同一个 `httpx2` 连接池，覆盖 DeepSeek 工具 API 的四个端点——`/v1/tools/ocr`、`/v1/tools/asr`、`/v1/tools/tts` 与 `files`。这些调用按页、按音频秒、按字符计费，所以**不做自动重试**：读超时后服务端可能已经开始处理，重试会重复计费；重试与否交给调用方决定。配置在 `providers.<name>.media`：`enabled`、`base_url`、`ocr_path`、`asr_path`、`tts_path`、`files_path`、`timeout_seconds`、`max_upload_bytes`、`max_audio_bytes`、`max_pages`、`max_chars`、`voice_id`、`format`、`purpose`。
- 新增工具 `ocr`：PDF、Word、PowerPoint、PNG/JPEG/WebP/GIF/BMP/TIFF 逐页识别为文字。`purpose` 为 `text_recognition`（默认，丢弃文档里的图）或 `rich_layout_recognition`（保留图的位置）。返回 `pages`（含每页 `index`、`text`、`finish_reason`）与拼接后的 `text`；某页 `finish_reason` 为 `length` 时标记 `truncated`。文件先经过沙箱路径策略与 100 MiB 上限检查，再离开本机。
- 新增工具 `transcribe`：语音识别输入。16 位 PCM WAV 或 Ogg Opus，≤ 8 MiB、≤ 120 秒，返回 `text`、`duration_ms`、`request_id`。
- 新增工具 `speech`：语音合成输出。把文本合成为音频并写入工作区路径（默认 `wav`），返回写入的路径与字节数。不自动播放：终端环境没有可靠的播放器，报告路径由调用方处理。
- 新增 `/attach <path> [purpose]`：通过 Files API 上传并解析文档，拿到 `file_id` 后随**下一条**用户消息一起发送，模型因此能按原始版式阅读该文档（`rich_layout_recognition` 会把文档里的图一起交给模型）。同一路径 + 相同内容只会上传一次：`upload()` 用 SHA-256 做键复用 `file_id`，重复 `/attach` 不再付费解析。
- 新增 `/listen <audio-path>`：把音频转写成文字，并把转写结果作为本轮的用户消息发送，因此语音输入与打字走完全相同的路径。
- 新增 `/say [text]`：朗读给定文本，未给文本时朗读上一条回答，音频写入工作区 `speech-<时间戳>.wav`。
- 新增会话标题：provider 预设里开启 `session_title.enabled` 后，请求体带上 `title: {"enabled": true}`，标题随回答一起返回（流式在最后一个 chunk 的 `delta.title`，非流式在 `message.title`；Messages 在 `message_delta.delta.title`，Responses 在顶层 `title`）。只有会话的**第一次**请求会索取标题——服务端最多为标题多等 5 秒，而标题拿到后不会再变。标题写入独立的 `title` 事件，`sessions` 命令与新字段 `title` 一起显示；`--session` 恢复后仍然保留。
- 新增用户元信息标记：`reminder` 块配置 `enabled`、`location`、`platform`（`App`/`Web`）、`language`，每个用户回合前插入一条 `{"role": "latest_reminder", "content": "<date>,<weekday>,<location>,<platform>,<language>"}`。星期按 `language` 自身语言书写（`中文` → `星期一`），未收录的语言回退英文。该角色只有 DeepSeek 的 Messages / Chat Completions 接受，所以由 provider 预设的 `latest_reminder: true` 逐家开启；Responses 与 `deepseek_web` 不会注入。
- 新增模型内容安全：provider 预设里 `safety_check.level` 为 `high` 时请求体带上 `{"safety_check": {"level": "high"}}`。拒答（Messages 的 `stop_reason: "refusal"`、Responses 的 `incomplete_details.reason: "content_filter"`、Chat 的 `finish_reason: "content_filter"`）被当作回合提前结束上报，不会当成正常回答。
- 网页搜索升级：结果按 `rerank_score` 降序、同分保持 provider 原序；先排序再去重，因此同一 URL 的多个镜像保留的是**分数最高**的那份（之前按出现顺序保留，可能丢掉更好的副本）；`web_tools.min_rerank_score` 可以过滤低质结果（默认 0 = 不过滤，≥1.5 为 provider 判定的优质）。`web_tools.default_need_content` 让 `need_content` 有默认值，模型省略该参数时采用它。工具描述里列出可用的搜索语法：`site:`、`-site:`、`-词`、`-"短语"`、`"精确短语"`、`lang:zh,en`、`after:`、`before:`。
- 新增 `providers.<name>.media` 与上面各扩展字段的配置校验：`session_title`/`safety_check`/`media` 必须是对象，`latest_reminder` 必须是布尔，`safety_check.level` 只能是 `low`/`high`，`reminder.platform` 只能是 `App`/`Web`，写错时报错并指出配置文件。

- 桌宠集成：新增 `minimalcode/clawd.py`，把会话生命周期上报给 [Clawd on Desk](https://github.com/rullerzhou-afk/clawd-on-desk) 的本地 `/state` 端点——提问（thinking）、工具执行（working）、子代理（juggling）、压缩（sweeping）、回合结束（attention）、失败（error）与会话结束。只发元数据：agent id、会话 id、状态、事件名、工具名、工作目录和平台，不发提示词、工具参数或文件内容。上报走一个后台守护线程，单次请求 1 秒超时；Clawd 没运行时探测失败后 5 秒内不再重试，因此不会拖慢工具循环。
- 桌宠集成：新增 `minimalcode clawd [status|install|remove|test]` 命令。`install` 把 MinimalCode 作为「自定义 HTTP Agent」写入 Clawd 的 `clawd-prefs.json`，`remove` 撤回。Clawd 把偏好设置放在内存里、并在移动桌宠或改设置时把整份快照写回文件，所以这两个动作在 Clawd 运行时拒绝执行：先退出 Clawd，注册后再打开它。`status` 显示运行状态、agent id 和偏好文件的 schema 版本；`test` 真发一条探测事件并解释 Clawd 的答复（200 已接受、204 未知或被关掉、无响应即未运行）。
- 桌宠集成：`install` 在偏好文件不存在时创建一个只含 `customApplications` 的文档，因此源码 checkout 不必先启动一次 Clawd 就能注册；文件存在但读取或解析失败时仍然报错，不覆盖用户已有设置。
- 桌宠集成：源码版与安装版的兼容性经核对无需补丁——Clawd 的「自定义 HTTP Agent」实现在 `src/custom-applications.js`、`src/server-agent-id.js`、`src/server-route-state.js`，这三个文件在 `v1.6.0` 标签与当前源码 HEAD 之间没有改动；两边共用同一份 `clawd-prefs.json`（`app.getPath("userData")`）与 `~/.clawd/runtime.json`。

### 变更

- 版本号升级到 1.7.0。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema；新增的工具名会进入 `tools.allow` 的可用集合，`--read-only` 保留 `ocr` 与 `transcribe`（只读文件、只上传），但不保留 `speech`（会写文件）。
- `minimalcode.media` 的 `__all__` 导出 `ProviderMediaClient`、`OCR_PURPOSES`、`DOCUMENT_PURPOSES`、`SPEECH_FORMATS`、`VOICE_IDS`；`minimalcode.reminder` 导出 `build_reminder`、`supports_reminder`、`weekday_name`、`PLATFORMS`、`UNSUPPORTED_PROTOCOLS`。
- 文档附件在会话里只保存一种中立形式（`attachments: [{"file_id": ...}]`），由 `OpenAICompatibleProvider._document_messages` 在协议层一次性转换成 Chat 的 `file`、Messages 的 `document` 与 Responses 的 `input_file`。会话文件因此可以在切换 provider 后重放：历史里的 `file_id` 会按新协议重新包装。
- `ProviderReply` 新增 `title` 字段；`OpenAICompatibleProvider` 新增 `extensions`、`set_title_request()`、`title_enabled`、`safety_level`、`latest_reminder_enabled`。`title`/`safety_check` 在 `extra_body` 之后合并，因此配置的附加字段无法覆盖它们。
- `Session` 新增 `title` 字段与 `set_title()`；标题以独立的 `title` 事件写入 JSONL，`SessionStore.list()` 新增 `title` 键（只扫描文件头部 64 行，不解析整份记录）。
- `ToolRuntime` 新增 `media_client` 参数与 `attach_document()`，`available_tool_schemas()` 新增关键字参数 `media_client`；`Agent` 新增 `attach()` 与 `pending_attachments`。
- `web_search` 的 `need_content` 现在允许省略（`null`）以采用 `web_tools.default_need_content`；显式传 `true`/`false` 的行为不变。
- `Agent` 新增 `clawd` 构造参数，以及 `session_start()` / `close()` 方法。不传 `clawd` 时使用空实现，因此没有桌宠的调用方（包括现有全部测试）不会发出任何网络请求。
- 未注册时不发送任何事件：Clawd 会接受不认识的 agent id 并把它并进 Claude Code 的子代理流，那比保持静默更糟。
- `Agent.new_session()` 会把 Clawd 的会话卡片切到新会话 id，而不是留下一个停留在 idle 的旧卡片。

## 1.6.0 - 2026-11-11

### 新增

- MCP：新增 `minimalcode/mcp/` 包，MinimalCode 可以直接连接 Model Context Protocol 服务器。三种传输都支持：`stdio`（子进程 + 换行分隔的 JSON-RPC）、`http`（streamable HTTP：一条消息一次 POST，响应可以是 JSON 或 SSE，带 `Mcp-Session-Id` 与 `MCP-Protocol-Version` 头）、`sse`（旧版 HTTP+SSE：长连接 GET 的 `endpoint` 事件给出 POST 地址）。仍只依赖 `httpx2`，没有引入 MCP SDK。
- MCP：服务器工具以 `mcp__<server>__<tool>` 暴露给模型，与内置工具同处一个 schema 列表。`tools/list` 的分页会被读到底；`inputSchema` 缺失或不是对象时按「无参数」处理，避免一个坏声明让整个请求被供应商拒绝；超过 64 字符或含非法字符的工具名会被规范化，截断时带原名的短哈希，两个规范化后同名的工具不会互相覆盖。
- MCP：工具结果按内容类型转换：`text` 原样保留，`image`/`audio` 只报告 MIME 与 base64 长度（不把二进制塞进上下文），`resource` 带 URI 输出文本或 blob 大小，`resource_link` 输出链接，只有 `structuredContent` 时渲染成 JSON；总长度受 `mcp.max_output_chars` 约束并首尾同时保留。`isError` 结果标记为 `status: error`，JSON-RPC 错误与超时变成 `ToolError`，不会终止回合。
- MCP：双向协议。客户端应答服务器的 `ping` 与 `roots/list`（返回当前工作区 URI），对 `sampling/createMessage`、`elicitation/create` 返回 `-32601`；`notifications/tools/list_changed` 会被记录，`/mcp refresh` 重新拉取工具列表并重建本会话的 schema。
- MCP：生命周期。启动时最多 4 个服务器并发连接；单个服务器启动失败（命令不存在、握手超时、协议错误）只记录在该服务器名下，其余服务器与所有内置工具照常工作。`/new`、`/model` 复用同一个管理器，不会重复拉起服务器；进程退出时统一 `terminate` → `kill` 并关闭管道。
- MCP：新增 `minimalcode mcp [--cwd DIR]` 命令，输出服务器状态、协议版本、服务器名/版本与工具清单的 JSON；不发起模型请求即可验证配置。
- MCP：新增 `/mcp` 交互命令查看服务器状态，`/mcp refresh` 重新发现工具并重建 schema（服务器启动后才出现的工具、或运行中新增的工具都能进入本轮会话）。
- 配置：新增 `mcp.enabled`、`mcp.startup_timeout_seconds`（默认 20）、`mcp.timeout_seconds`（默认 60）、`mcp.max_output_chars`（默认 60000）、`mcp.max_tools`（默认 200），以及 `mcp.servers.<name>`：`transport`、`command`、`args`、`env`、`inherit_env`、`cwd`、`url`、`headers`、`enabled`、`read_only`、`timeout_seconds`、`startup_timeout_seconds`、`include_tools`、`exclude_tools`。服务器名限定为 `[A-Za-z0-9][A-Za-z0-9_-]{0,31}`，因为它会成为工具名的一部分。
- 策略：`tools.allow` 现在也能写 MCP 名字，支持精确名、`mcp__<server>` 和 `mcp__<server>__*` 三种写法；写错时报错会列出已发现的 MCP 工具，或在服务器启动失败时附上失败原因。`--read-only` 保留服务器声明 `readOnlyHint: true` 的工具，或整台服务器配置了 `read_only: true` 时保留其全部工具。

### 变更

- 版本号升级到 1.6.0。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- `minimalcode.mcp` 的 `__all__` 导出 `MCPClient`、`MCPManager`、`MCPServerConfig`、`MCPTool`、`MCPError`、`MCPTimeout`、`TOOL_PREFIX`、`sanitize_tool_name`；内部实现按 `protocol`、`transport`、`client`、`manager` 分工。
- `Agent.status()` 增加 `mcp` 字段（服务器状态、工具数、错误与提示），已有字段含义不变；`/status` 的 JSON 因此多一个键。
- 没有配置 MCP 服务器时不启动任何线程或子进程，`mcp.servers` 默认为空对象，零开销。
- stdio 服务器默认只继承解释器与运行所需的基础环境变量（`PATH`、`HOME`/`USERPROFILE`、`SystemRoot`、`TEMP`、`LANG` 等），不再默认拿到父进程里的 API key；需要全量继承时设 `inherit_env: true`，或把具体变量写进 `env`。`cwd` 经过与文件工具相同的沙箱路径策略，默认就是工作区。

### 修复

- MCP：`ToolRuntime` 构造失败（例如 `tools.allow` 写错工具名）时会关闭刚启动的服务器，而不是留下子进程继续持有工作区目录。
- MCP：未发现的 `mcp__...` 名字报 `unknown tool`，而不是被 `tools.allow` 的检查误报成「被禁用」。
- MCP：只有 `mcp__` 前缀且确实在当前索引里的名字才会走 MCP 分发；拼错或已消失的工具名不会再被转发给任何服务器。

### 文档

- `README.md` 更新当前版本、特性、快速开始、CLI 参考、交互命令、工具列表、项目结构与 1.5.4 → 1.6.0 升级说明；`docs/configuration.md` 新增 MCP 章节（三种传输、每个配置键、安全边界、示例）；`docs/architecture.md` 增加 `mcp/` 模块职责与性能取舍；`docs/compatibility.md` 记录 1.6.0 只有新增，没有破坏性变更。

### 测试

- 新增 `tests/test_mcp.py`：真实子进程的 stdio 服务器覆盖握手、分页发现、工具调用、结构化结果、图像内容、JSON-RPC 错误、超时、`roots/list`、`cwd`/环境变量边界、工具名冲突、启动失败降级、运行中工具变更与刷新；HTTP 传输覆盖 JSON/SSE 响应、会话头与协议版本头、错误状态；旧版 SSE 覆盖 `endpoint` 事件与 POST 目标；另覆盖配置校验、`${VAR}` 重定型、凭据打码、`tools.allow` 通配与 `--read-only` 策略，以及 Agent 工具循环实际调用 MCP 工具。

## 1.5.4 - 2026-11-10

### 修复

- 沙箱：`--`（选项结束标记）被当成目录选项。`_directory_option_value` 只要求前一个词以 `--` 开头，于是 `grep -rn . -- ~/.ssh`、`cp -a -- ~/.ssh /tmp/exfil` 这种「`--` + 裸敏感目录」的形状整条被豁免，私钥可以被列出或复制。现在豁免只认已知目录选项（`--home`、`--dir`、`--cwd`、`--chdir`、`--directory`、`--prefix`、`--project`、`--work-tree`、`git -C`），并支持 `--home=<dir>` 这种粘值写法。
- 沙箱：组合短选项没被当成内联命令。`_INLINE_FLAGS` 是精确匹配，`bash -ec 'cat .env'`、`sh -xc 'cat .env'` 的引号内容被当作数据，而同样内容跟在 `-c`/`-lc` 后面就会被扫描。现在任何以 `c` 结尾的单短横组合都与 `-c` 同等对待。
- 沙箱：PowerShell 的 `-EncodedCommand` 没被解码。blob 只按普通词检查，`pwsh -EncodedCommand <UTF-16 的 Get-Content .env>` 读得到凭据，而 `pwsh -Command 'Get-Content .env'` 会被拒绝。现在敏感门也会解码并扫描，解不开的按不透明处理（fail closed）；解码与缩写规则和网络门共用同一份实现，避免两份规则漂移。
- 沙箱：裸反斜杠转义没被还原。POSIX shell 在分词前会消掉 `\`，`cat \.env` 与 `cat .en\v` 打开的就是被拒绝的那个文件。现在未加引号的词额外检查去掉反斜杠后的拼写；引号内的文本仍按字面文件名处理，所以 `rg '\.env'` 不会误报。
- 沙箱：敏感词判定在异常时 fail open。`Path(...).expanduser()` 抛错时整词被当成无害；现在退回按字面量判断（`~nosuchuser/.ssh/id_rsa` 仍然命中）。
- 沙箱网络策略：`curl -X POST` 被读成代理。`_HOST_OPTION_RE` 带 `re.IGNORECASE`，`-x` 连 `-X` 一起匹配，`POST` 成了 allowlist 候选主机，指向白名单主机的合法请求被拒绝。现在 `-x` 大小写敏感，`-x host`、`-xhost:port`、`--proxy=`、`--socks5*` 照旧生效。
- 沙箱网络策略：`python -c` 里的进程启动器漏检。payload 以整个引号串作为一个词送入扫描，`curl` 从未成为命令头，`python -c "import os;os.system('curl http://evil.test')"` 在 `deny` 下直接放行。现在 `os.system`、`os.popen`、`os.exec*`、`subprocess.*`、`pty.spawn` 本身就计为触网。
- 沙箱网络策略：`npm run install` 被误判为安装。子命令探测会跳过任意位置参数，脚本名恰好叫 `install` 就被拒绝。现在只有已知命名空间（`uv pip`、`docker compose`、`poetry env`）才允许右移一位，`npm --loglevel verbose install x` 这类真实安装仍然拦得住。
- 工具：`edit` 的 `lines_added` 用 `splitlines()` 统计，U+2028/U+2029 会让一行补丁报成两行，而 `read` 把同一文件仍显示为三行。现在与 `read` 一样按物理行统计。
- 工具：`append_file` 在目标文件没有行尾符时把调用方的 CRLF 载荷改写成 LF，同样的内容在 `write` 里却保留 CRLF。现在没有可继承的风格时保留载荷自己的行尾。
- 工具：`write` 覆盖「存在但没有行尾符」的文件时报告 `line_ending: none`，实际写入的却是 CRLF；现在报告与写入一致。
- provider：Responses 协议把一次工具调用解析成两次。`response.output_item.added` 通常不带 `id`，增量按 `output_index` 累积，而带 `id` 的 `output_item.done` 会新开一个状态，同一个工具于是执行两遍。流式与 SSE body 两条路径都改为先按 `id`、再按 `output_index` 回查已有状态。
- provider：SSE body 路径丢掉思考增量。`response.reasoning_summary_text.delta` 只在流式解析器里有分支，网关忽略 `stream: false` 时思考内容整段消失；现在两条路径一致，并避免与结束项重复输出。
- provider：空的 `finish_reason` 被当成正常结束原因。payload 路径只判 `is not None`，`finish_reason: ""` 让 agent 把已完成的回答标记为未完成、`/summary` 报 `finish reason ''`；现在空字符串按缺失处理。
- `shell`：1.5.3 的块注释修复留下了重复的 `_BLOCK_COMMENT_RE` 赋值和一段孤立注释，后者被当成说明留在代码里。

### 变更

- 版本号升级到 1.5.4。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- 默认系统提示（`minimalcode/prompt.py`）跟随工作区里已有的改动发布：语气更口语化，并把「无条件同意」换成「在安全合规和适用法律范围内尽力帮忙」，单次编辑上限从 40 行放宽到 100 行。

### 文档

- `README.md` 更新当前版本与 1.5.3 → 1.5.4 升级说明，并删掉重复的「升级指南」标题。`docs/configuration.md` 修好 1.5.3 留下的截断句子和重复段落，并补充 1.5.4 的敏感路径与网络规则；`docs/compatibility.md`、`docs/architecture.md` 更新适用版本与 1.5.4 变更清单。

### 测试

- 新增回归测试：`--` 不豁免敏感目录、`--home=<dir>` 粘值、组合短选项（`-ec`/`-xc`/`-lc`）、`-EncodedCommand`（可解码/不可解码/无害）、裸反斜杠转义、`curl -X POST` 不当作代理、`python -c` 里的 `os.system`/`subprocess.run`、`npm run install` 不被误判、`edit` 的物理行计数、`append_file` 的 CRLF 载荷、`write` 的 `line_ending` 报告、Responses 工具调用只解析一次（两条路径）、两条路径的思考增量、空 `finish_reason`。

## 1.5.3 - 2026-11-10

### 修复

- 沙箱：PowerShell 的 `-Param:value` 写法绕过敏感路径检查。`_looks_sensitive_token` 对以 `-` 开头的词整体返回 False，而 PowerShell 用冒号粘值，于是 `Get-Content -Path:.env`、`Get-Content -LiteralPath:C:\x\.env`、`Set-Content -Path:.env` 都读得到 `Get-Content .env` 会被拒绝的明文。现在冒号后面的值同样参与判定，纯选项名（`rg --hidden`）照旧跳过。
- 沙箱：转义引号让引号配对翻转。两个扫描器都不认转义，`printf "a\"b"; cat .env` 和 ``Write-Output "a`"b"; Get-Content .env`` 里的 `\"` / `` `" `` 被当成收尾引号，`;` 之后的整段成了「引号内数据」，凭据被 `shell` 原样打印。现在按 POSIX 与 PowerShell 两种转义各遮蔽一次再合并结果，只增加命中、不减少。
- 沙箱：行续行符把命令名和文件名拆成两段。POSIX 在分词前会把 `\`+换行、PowerShell 会把 `` ` ``+换行、`cmd` 会把 `^`+换行消掉，而扫描器先在裸换行处切分，`cur\`+换行+`l` 只剩 `cur` 和 `l` 两个无害的词，`curl` 不再被识别；`cat .en\`+换行+`v` 同样漏检。现在两种扫描器都先合并续行符。
- 沙箱网络策略：未知选项的独立取值把真正的子命令顶到第二位。`_network_subcommand` 只跳过 `_SUBCOMMAND_OPTION_VALUES` 里有记录的选项值，`--loglevel verbose`、`--log /tmp/pip.log`、`--config /tmp` 的第一个位置参数被当成子命令，随即 `return False`，`npm --loglevel verbose install lodash`、`pip --log /tmp/pip.log install requests`、`docker --config /tmp run …` 在 `deny` 下直接放行、`allowlist` 下跳过主机比对。六次探测的循环本来就是为这种情况写的，非匹配 token 现在继续探测而不是结束。
- 沙箱网络策略：同一条转义引号问题在 `_segments` 上重复出现，`;` 之后真正的 `curl` 完全没有进入 `_all_command_heads`。
- 沙箱审计：`https://<token>@host` 这种只有凭据、没有冒号的 URL 用户名不被脱敏，`AWS_SECRET_ACCESS_KEY=…` 这种关键字带后缀的键也匹配不到（正则要求 `secret` 后紧跟 `=`/`:`）。`git clone` / `aws` 正是被网络策略拒绝的命令，整串凭据会进入 `SandboxDenial.target`，再由 `/status` 的 `recent_denials` 输出给用户和模型。
- 工具：`grep` 在 CRLF 文件上的 `$` 锚点两种引擎结果相反。`--crlf` 让 ripgrep 把行的内容结束在 `\r` 之前，而 Python 引擎本来就会 `rstrip("\r\n")`，`search.py` 里「ripgrep 不会找到」的注释恰好说反了：`needle$` 只有装了 rg 才返回空。现在 rg 调用带 `--crlf`，三种引擎一致。
- 工具：UTF-8 BOM 让 `^` 锚点永远匹配不到第一行。Python 引擎用 `utf-8` 打开，U+FEFF 留在行首，`^first` 不匹配，而不带 `^` 的同一模式又把 BOM 写进结果文本；ripgrep 会先剥掉 BOM。现在两处都改成 `utf-8-sig`。
- 工具：超过 `tools.max_file_bytes` 的文件在两种引擎下行为不一致。Python 引擎直接跳过，ripgrep 的 `--max-filesize` 却只作用于目录遍历，显式给出的文件照样搜索；同一个 `grep` 调用在有/无 rg 时一个返回命中、一个返回空。现在目录遍历两边用同一个上限，显式指定超大文件则报 `file is too large for grep` 并带上实际字节数与上限。
- 工具：`powershell_heredoc_delimiter` 把 PowerShell 块注释当成 bash heredoc。`<#` 的 `#` 只结束所在行，注释体里的 `cat <<EOF` 被当成待执行代码，`shell` 于是以「PowerShell 7 不支持 bash heredoc」为由拒绝了合法命令。现在块注释在扫描前整段移除。

### 变更

- 版本号升级到 1.5.3。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。

### 文档

- `README.md` 更新当前版本与 1.5.2 → 1.5.3 升级说明；同时删掉「多供应商切换」里 36 个预设的重复旧条目（1.5.2 起是 37 个）。`docs/configuration.md` 补充 `grep` 的 CRLF/BOM/大小上限说明和敏感路径的新规则，`docs/compatibility.md`、`docs/architecture.md` 更新适用版本与 1.5.3 变更清单。

### 测试

- 新增回归测试：`-Path:.env`、转义引号（POSIX 与 PowerShell）、续行符（`\` 与 `` ` ``）、未知选项后的网络子命令、转义引号后面的 `curl`、续行符拆开的 `curl`、URL 内 token 与 `AWS_SECRET_ACCESS_KEY` 脱敏、rg 调用带 `--crlf`、BOM 下的 `^` 锚点与结果文本、超大文件的显式报错与目录跳过、PowerShell 块注释不是 heredoc。

## 1.5.2 - 2026-11-09

### 新增

- 供应商：`protocol: "deepseek_web"` 直连 chat.deepseek.com 的网页接口，并新增 `deepseek-web` 预设。请求体、JSON-Patch 流式回复和 `x-ds-pow-response` 工作量证明都按浏览器的方式处理；证明用 DeepSeek 自己的 wasm 模块在本机通过 wasmtime 求解，模块随 wheel 发布，缺失时才下载到 `~/.minimalcode/cache`。wasmtime 是可选依赖 `minimalcode[deepseek-web]`，默认安装仍然只需要 `httpx2`。
- 供应商：该协议没有函数调用，工具 schema 渲染进 prompt，调用从回复里解析回来；同时接受约定的 `<<<TOOL_CALLS>>>` JSON 块、裸 JSON 数组和 DeepSeek 原生的 DSML `invoke`/`parameter` 标记，`tool_mode: "none"` 可整体关闭。
- 配置：新增 `cookie`、`cookie_env`、`model_type`、`web_search`、`pow_wasm_path`、`tool_parse_retries` 供应商键；`web_search` 与其它布尔键一样参与 `${VAR}` 展开和类型校验。
- 打包：`minimalcode/provider/sha3_wasm_bg.wasm` 进入 wheel 与 sdist，CI 的产物断言同时检查 `defaults.json` 和该 wasm。

### 修复

- 供应商：`deepseek_web` 的会话 id 读的是 `biz_data.chat_session.id`，而真实服务端把它放在 `biz_data.id`，于是每个回合都报 "session create returned"；现在优先读 `biz_data.id`，旧结构保留为回退。
- 供应商：`deepseek_web` 的补全请求缺 `stream: true` 和 `client_stream_id`，服务端因此只回一整段非 SSE JSON，解析器随即以 "returned application/json instead of text/event-stream" 失败；现在两者都按浏览器格式发送。
- 供应商：`deepseek_web` 的解算器把 challenge/prefix 写进复用的大缓冲（256 字节）。wasm 模块按传入长度接管并释放这块内存，长度与分配不一致时直接 `unreachable` trap，所有 pow 求解都会失败；现在每次按精确长度分配（并注明为什么不能复用、也不显式 free）。
- 供应商：`deepseek_web` 的 pow 票据写在共享客户端上，会跟着下一回合的 `chat_session/create` 和 `create_pow_challenge` 一起发出，而票据是按 `target_path` 签发的；现在请求发出后立即移除。
- 供应商：`deepseek_web` 的 cookie 在会话创建和挑战请求之后才附加。Bearer token 才是凭据，但部署在检查 cookie 的 WAF 后面时首个握手会被拒；现在 cookie 在任何握手之前安装，且仍为可选（缺失不再报错）。
- 供应商：`deepseek_web` 的 `model_type` 永远取预设值，`-m` / `/model deepseek-web/<mode>` 选择被静默丢弃；现在显式选择的模型优先，只有模型仍是预设默认值时才回落到 `model_type`。
- 供应商：`DEEPSEEK_WEB_TOKEN` 里带 `Bearer` 前缀时被拼成 `Authorization: Bearer Bearer …`；现在前缀被去掉再构造头。
- 供应商：`deepseek_web` 把普通 JSON 回答当成工具调用。回复以 `{`/`[` 开头且含 `"name"` 就进入工具解析，`{"name": "Alice", "age": 30}` 会抛解析错误或产生幻影调用，答案被丢弃；现在只有同时出现参数键时才按工具调用处理。
- 供应商：`deepseek_web` 把无法解析的字符串参数包成 `{"value": "<原文>"}` 交给工具。工具收到的不是模型写的参数而是垃圾，而且绕过了本来为语法错误准备的重试；现在这种调用触发一次带原因的纠正回合，参数只接受 JSON 对象或数组。
- 供应商：`deepseek_web` 的 JSON 修复会改写字符串里的逗号。`_strip_trailing_commas` 用正则匹配“逗号 + 右括号”，`"a, }"` 这类参数值被改成 `"a }"`；现在扫描时跳过字符串内容。
- 供应商：`deepseek_web` 缺少 `type` 的流片段被整段丢弃，`type` 大小写不一致时也一样；现在按大小写不敏感匹配，无类型片段按答案显示，`response/content` 补丁也计入正文。
- 供应商：`deepseek_web` 的 DSML 标签只匹配到名字，属性留在清洗后的值里（`name="path"` 会进工具参数），未闭合的标签还会吞掉后续内容；现在完整标签整段消费，只有结尾处的截断标签按开标签处理。
- 供应商：`deepseek_web` 的 pow 求解在 wasmtime 缺失、模块损坏或挑战字段缺失时抛 `ImportError`/`KeyError`，绕过 `ProviderError` 通道；现在都转成带安装提示或缺失字段名的 `ProviderError`。
- 供应商：`_read_body` 只捕获 `httpx2.HTTPError`，而读取路径也可能抛出裸 `OSError`/`ssl.SSLError`，TLS 被重置时以 traceback 结束；现在同样映射为 `ProviderError`，代理提示得以生效。
- 配置：内联 `cookie` 在 `config show` 中以明文输出；现在与 `api_key` 一样脱敏，`cookie`/`cookie_env` 也做字符串类型校验。
- 供应商：`deepseek_web` 在随包 wasm 缺失时会从 CDN 或第三方镜像下载并直接执行，没有任何完整性校验；现在下载结果必须匹配随包模块的 SHA-256，否则拒绝落盘并报告摘要。
- 测试：`tests/test_config.py` 的预设端点断言曾被放宽为四种后缀的并集，`openai_chat` 端点写成 `/chat/completion` 也能通过；现在按协议逐个断言。

### 变更

- 版本号升级到 1.5.2。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。

### 文档

- `README.md` 更新当前版本、协议列表与预设数量（37 个），新增 1.5.1 → 1.5.2 升级说明和可选依赖安装方式；`docs/configuration.md` 重写 DeepSeek 网页版小节（`userToken` 认证、会话 id、流式字段、`tool_parse_retries`、`-m` 选择 `model_type`、wasmtime 安装）；`docs/architecture.md` 补 `deepseek_web.py` 模块行；`docs/compatibility.md` 更新适用版本与 1.5.2 兼容说明。

### 测试

- 新增回归测试：cookie 先于握手且缺失不报错、票据不残留、`Bearer` 前缀不重复、裸 JSON 回答不被当作调用、字符串参数无法解析时抛出、JSON 字符串参数正确解码、修复不再改写字符串内逗号、`model_type` 覆盖、pow 挑战缺字段/非对象、握手返回非对象 JSON、无类型片段与 `response/content` 显示、会话 id 两种形状、`stream`/`client_stream_id` 字段、随包 wasm 存在且能用已知挑战解出答案 32186、预设端点按协议断言。

## 1.5.1 - 2026-11-08

### 修复

- 沙箱：给敏感路径加引号即可绕过。`sensitive_command_paths` 对带引号的词只在“前一个是 `-c`/`-Command` 等内联旗标”时才扫描，其余引号词一律当数据，于是 `type ".env"`、`Get-Content '.ssh/id_rsa'` 原样返回明文，而不加引号的同一命令会被拒绝。现在引号内的单 token 也参与判定；`git commit -m "document .env"` 这类多词载荷照旧放行。
- 沙箱：`--home <目录>` 被当成凭据读取。上一条收紧后，配置目录名为 `.MinimalCode` 的路径会命中敏感目录规则，而子代理正是用 `minimalcode --home <dir>` 启动的，于是所有 `subagent` 调用都被拒绝。现在“`--长选项` + 纯目录名”不算读凭据（`Get-Content -Path "C:\x\.ssh\id_rsa"` 仍被拒绝）。
- 沙箱网络策略：`-xhost:port` 这种粘连写法不参与 `allowlist` 比对。`_HOST_OPTION_RE` 要求旗标后是 `=` 或空白，curl 的短选项粘连形式匹配不上，`allowed_hosts` 里的 URL 可以经任意代理改道；现在粘连形式也会贡献主机。
- 沙箱网络策略：外层命令里的 PowerShell 下载语句不被分析。`_NESTED_NETWORK_API` 只作用于内联子命令，而本工具的 Windows shell 本身就是 PowerShell，`(New-Object Net.WebClient).DownloadString('http://…')` 直接输入时既没有客户端名也没有 URL scheme，`deny` 放行；现在外层命令也做一次窄匹配（需要 `New-Object …WebClient` 或 `DownloadString(`/`DownloadFile(`）。
- 沙箱网络策略：`py -3 -c …` 与 `python3.12 -c …` 的内联脚本从不被检查。内联宿主名是精确集合，带版本号的名字和 Windows 官方启动器 `py` 都不在里面，`deny` 下这两条都能直接联网；现在按去掉版本号的名字判定，并加入 `py`。
- 沙箱网络策略：`\\?\UNC\host\share` 不被识别。`_UNC_PATTERN` 用 `(?![\\?])` 排除本地长路径 `\\?\C:\…`，同时把扩展长度的远程路径一并排除了；现在 `\\?\UNC\` 有独立分支，主机名照常进入 `allowlist` 比对。
- 沙箱审计：带引号的凭据值以明文进入拒绝记录。脱敏规则的值部分是 `[^\s'\"]+`，紧跟在旗标后的是引号时必然失败，`curl -b "session=…"`、`curl -H "Cookie: session=…"`、`curl --header "X-Token: …"` 原样写进 `SandboxDenial.target`，再由 `/status` 的 `recent_denials` 输出；现在带引号的值一并脱敏。
- 供应商：Chat 省略 `index` 且 `id` 只随首片发送时，参数续片被当成新调用丢弃，首个调用只剩半截 JSON，`finish_reason` 仍是 `tool_calls`，残缺参数会被直接执行。现在无 `id` 的续片归入上一个调用。
- 供应商：同一 `index` 被复用给新调用时，不带 `id` 的续片仍写回旧调用，两个调用的 `arguments` 同时损坏。现在每个槽位记录自己对应的 wire index，续片跟随替换后的调用。
- 供应商：连接重试的每次尝试不受 `timeout_seconds` 约束。预算只裁剪了退避 sleep，单次连接超时仍是 20 秒，`timeout_seconds=30` 时最坏约 40 秒才报错；现在每次尝试按剩余预算下发 `Timeout`，预算用尽即停止。
- 工具：`edit` 的越界提示会把整份文件灌进工具错误。`end_line` 远大于总行数时 `nearest_end` 等于总行数，提示里拼接全部行，20 万行文件产生 3.7 MB 错误文本并进入下一轮请求；现在只显示前 40 行并标注省略区间。
- 工具：`write` 覆盖超大文件时整份读入内存。仅为了保留行尾风格与 Python 校验回滚镜像就 `read_bytes()`，2 GB 文件直接 `MemoryError`；现在与 `edit`/`append_file` 一致，超过 `tools.max_file_bytes` 时返回明确的 `file is too large for write`。
- 工具：`grep(path=<单个文件>, glob=…)` 在有/无 `rg` 时结果相反。ripgrep 不对命令行上显式给出的文件应用 `--glob`，Python 回退会过滤，同一个调用在装了 `rg` 的机器上返回不匹配的文件；现在单文件目标先按 glob 判定（以父目录为根），两个引擎一致。
- 工具：`subagent` 报告的超时可能与实际生效值不一致。`run_shell` 硬上限 3600 秒，而工具结果原样回显配置值，`subagent.timeout_seconds=7200` 时声称 7200 秒、实际 3600 秒被杀；现在统一用 `shell.MAX_TIMEOUT_SECONDS` 裁剪后再回报。
- CLI：stdio 没有固定编码，管道与子代理的中文被损坏。`_configure_stdio` 只设了 `errors="replace"`，Windows 管道默认用 ANSI 代码页：`… | minimalcode -p` 的任务文本按 cp936/cp1252 解码，输出方向被替换成 `?`，而 `errors="replace"` 让这一切静默发生。现在 stdio 固定 UTF-8，子进程环境额外设置 `PYTHONUTF8=1`。
- 配置：`settings.json` 里的 `thinking` 大小写敏感。`--thinking High` 会被 argparse 归一化并接受，同样的值写进配置文件却直接 `ConfigError`；现在校验前去空格并转小写。
- CLI：交互模式下以 `/` 开头的多行粘贴被整段丢弃。命令分派全部落空后按“未知命令”处理，`/dev/null 相关脚本` 这类粘贴内容根本到不了模型；现在只有单行才按未知命令处理。

### 变更

- 版本号升级到 1.5.1。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema；`shell.MAX_TIMEOUT_SECONDS` 是新增常量。
- 可观察的行为变化（均为收紧或纠错）：引号内的敏感路径同样被拒绝；`--home <目录>` 形式不再被误拒；`-xhost:port`、`\\?\UNC\…`、外层 `WebClient` 下载、`py`/带版本号解释器的内联脚本计入网络检查；审计记录中带引号的凭据被脱敏；Chat 续片不再截断或串包；每次请求尝试受剩余预算约束；`edit` 越界提示与 `write` 超大文件有明确上限；单文件 `grep` 的 glob 语义在两引擎间一致；管道 stdio 固定 UTF-8。

### 文档

- `docs/configuration.md` 修正被拼接损坏的后端段落（重复两遍的 `firejail`/`sandbox-exec`/`docker` 描述），并补充引号内敏感路径、`--home` 例外、`-x` 粘连形式、`\\?\UNC\`、外层 `WebClient` 与带版本号解释器；`docs/architecture.md`、`docs/compatibility.md` 更新适用版本与 1.5.1 兼容说明；`README.md` 更新当前版本与 1.5.0 → 1.5.1 升级说明，并去掉重复的“升级指南”标题（`CHANGELOG.md` 顶部重复的“更新日志”标题一并删除）。

### 测试

- 新增回归测试：引号内 `.env` / `id_rsa` 的拒绝与多词引号载荷的放行、`--home <目录>` 不被误拒、`py -3 -c` 与 `python3.12 -c` 的内联脚本、外层 `WebClient` 下载（并保证 `rg "DownloadString"` 不误判）、`-xhost:port` 的 allowlist 比对、`\\?\UNC\` 主机提取、带引号的 `-b`/`-H`/`--header` 脱敏、Chat 无 `index` 续片与复用 `index` 的续片、每次连接尝试的超时预算、`edit` 越界提示的行数与体积、超大文件 `write` 的拒绝、单文件 `grep` 的 glob 一致性、`_clamp_timeout` 与 `run_shell` 上限一致、stdio 固定 UTF-8、子进程 `PYTHONUTF8`、`thinking` 大小写、以 `/` 开头的多行粘贴。

## 1.5.0 - 2026-11-07

### 修复

- 沙箱：`shell` 命令读到了 `read` 拒绝的凭据。敏感文件规则一直只作用于文件工具，`run_argv` 从不检查命令里出现的路径，因此 `type .env`、`cat ~/.ssh/id_rsa` 在任何后端下都返回明文，审计里只留下工具侧的一条拒绝；默认配置 `sandbox.enabled: false` 同样如此。现在命令串里未加引号的敏感路径会被拒绝并记入审计，`cmd /c "type .env"`、`pwsh -Command "Get-Content .env"` 的内联命令会递归扫描，而 `git commit -m "document .env"` 这类引号内的数据不受影响。
- 沙箱敏感名单漏判：`.envrc`（direnv 惯例导出真实 token，与已拦截的 `.env` 只差一个字符）、`secrets.yaml` / `secrets.yml` / `secrets.toml`、`credentials.yaml` / `.yml` / `.toml`、`.git/config`（remote URL 常带 token）此前全部放行，`read` 与 `grep` 都能拿到。现在这些名字被拦截，搜索排除 glob 也逐条补上（`credentials.*` 会连带隐藏 `credentials.py`，所以按扩展名逐条列出）；`secrets.py`、`credentials.py` 仍然可读。
- 沙箱：容器/命名空间后端的 `allowlist` 实际等同 `allow`。`bwrap` 加 `--share-net`、docker 用 `--network bridge`、firejail 不加 `--net=none`、`sandbox-exec` profile 不加 `(deny network*)`，于是 `allowlist` 下后端进程完全放行出口，唯一控制只剩可被绕过的字符串门禁。现在只有 `allow` 放开网络；`allowlist` 与 `deny` 一样隔离网络，主机比对仍在命令门禁里完成（新增 `SandboxPolicy.isolates_network` 只读属性表达这一点）。
- 供应商：SSE 事件被拆成多行 `data:` 时整条丢弃。规范允许一个事件的 JSON 跨多个 `data:` 字段，逐行 `json.loads` 全部失败后 `continue`，内容不进 `content`：Chat 返回空回答且 `finish_reason='stop'`，Anthropic 直接抛 `provider returned an empty stream`。现在 Chat / Responses / Anthropic 三处共用 `iter_sse_data` 先按空行组装事件再解析，同时兼容“每条 `data:` 就是一条完整事件、没有空行分隔”的网关（这类流在缓冲已能解析为完整 JSON 时立即产出）。
- 供应商：Chat 服务器省略 `index` 时并行工具调用串包。两个调用交错到达且每个片段都带 `id` 时，后一个调用的参数续片会被当成第 3 个调用、随后因没有名字被丢弃，第一个调用只剩半截 JSON；现在没有 `index` 的片段先按 `id` 反查已有调用，首个片段缺 `id` 时由后续片段补上。
- 供应商：`arguments` 以对象形式到达时被丢弃。第 240 行的 `and not entry["arguments"]` 让完整对象在已有字符串片段时被忽略，最终留下 `{"path":` 这样的无效 JSON；对象形式现在是完整值，直接覆盖片段，并把该调用标记为已完成，避免后续杂散片段再拼接。
- 沙箱：Windows 控制台输出解码成 U+FFFD。`_decode_output` 一律 `utf-8, errors="replace"`，而 `_child_env` 只给 Python 子进程设了 `PYTHONIOENCODING`；`cmd` 内建命令、`type`、本地化工具写出的 cp936 / cp1252 字节全部损坏且不可恢复。现在先严格按 UTF-8 解码，失败后再依次尝试当前控制台输出代码页、OEM 代码页与 locale 编码。

### 变更

- 版本号升级到 1.5.0。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema；`SandboxPolicy.isolates_network` 是新增的只读属性。
- 可观察的行为变化（均为收紧或纠错）：`shell` 命令里的敏感路径被拒绝（`sandbox.allow_sensitive_files=true` 可放行）；`.envrc`、`secrets.yaml`、`credentials.toml`、`.git/config` 等被拦截；容器后端在 `allowlist` 下不再放行网络；跨行 `data:` 事件不再丢失；省略 `index` 的并行调用保留各自参数；非 UTF-8 的控制台输出按本地代码页解码。

### 文档

- `README.md` 更新当前版本与 1.4.3 → 1.5.0 升级说明；`docs/configuration.md` 补充 `shell` 命令的敏感路径检查、扩充后的敏感名单与 `allowlist` 的后端网络隔离语义；`docs/architecture.md`、`docs/compatibility.md` 更新适用版本与 1.5.0 的兼容说明。

### 测试

- 新增回归测试：`type .env` / `cat .ssh/id_rsa` / `cmd /c "type .env"` 在开启与关闭沙箱两种模式下的拒绝、引号内 `.env` 不被误拒、`.envrc` 与 YAML/TOML 凭据文件与 `.git/config` 的判定（并保证 `secrets.py` 不被误判）、`allowlist` 在三种后端下隔离网络、跨行 `data:` 事件、省略 `index` 的交错并行调用、对象形式 `arguments` 覆盖片段、cp936 字节与普通 UTF-8 的解码。

## 1.4.3 - 2026-11-07

### 修复

- 沙箱网络策略：`env -S 'curl …'` / `env --split-string 'wget …'` 曾整体放行。`-S` / `--split-string` 的值本身就是待执行命令，`_WRAPPER_ARGUMENTS["env"]` 却把它当普通取值选项跳过，于是 `deny` 与 `allowlist` 都只看到一个无害的 `env`；现在该值被取出并作为内联命令重新扫描。
- 沙箱网络策略：`py -3 -m pip install …`、`py -m pip install …`、`python -mpip install …`、`python -m pip3 install …` 不被识别为装包。原来的序列正则只认 `python[0-9.]*\s+-m\s+pip`，漏掉 Windows 的 `py` 启动器、版本选择器、紧贴拼写和带版本号的模块名；这几种写法都能在 `deny` 下从索引装上任意包。
- 沙箱网络策略：内联脚本里的间接网络调用不可见。`_NESTED_NETWORK_API` 只覆盖 `requests` / `urllib` / `httpx` / `socket` 等名字，`pwsh -c "IEX (New-Object Net.WebClient).DownloadString('http://…')"` 与 `powershell -Command "(New-Object Net.WebClient).DownloadFile(…)"` 这种 Windows 上最常见的落地写法不含任何客户端名，检查完全没有触发；现在 `webclient` / `downloadstring` / `downloadfile` 计入嵌套网络 API。
- 沙箱网络策略：`copy \\host\share\x out.txt`、`type \\host\share\s.txt` 这类 UNC 路径不产生任何网络信号。它们走 SMB，命令行里既没有客户端名也没有 URL scheme，`deny` 放行外发与拉取，`allowlist` 也因为拿不到主机名而无法判定；现在 UNC 主机同时作为检测信号与 `allowed_hosts` 的比对来源。
- 沙箱审计：紧贴标志的凭据以明文进入拒绝记录。脱敏正则要求 `-u` / `--user` 与值之间有空格，`curl -uadmin:hunter2`、`curl --user=admin:hunter2`、`mysql -phunter2` 原样写进 `SandboxDenial.target`，再由 `/status` 的 `recent_denials` 输出，审计环缓冲变成了凭证明文副本。现在 `-u` / `--user` / `--password` / `-b` / `--cookie` / `-H` / `--header` 的紧贴与 `=` 形式都脱敏；`-p` 只在值紧贴标志时脱敏，`docker run -p 8080:80` 的端口映射保持可读。
- 文件：`write` 静默丢掉文件原有的 UTF-8 BOM。`read` 用 `utf-8-sig` 解码，`edit` 会保留 BOM，只有 `write` 按裸 `utf-8` 编码，`read` → `write` 往返就改变了整个文件的编码标记；现在原文件带 BOM 时写回同样的 BOM。
- 文件：校验器自身失败被当成“新内容有错”。`_ruff_diagnostics` 在 ruff 退出码非 0 且无可解析诊断时（工作区的 `pyproject.toml` 含未知 `select`、ruff 版本不支持某项配置）合成一条 `ruff [exit]` 诊断，新建文件的前置诊断为空，于是被判为新增诊断，刚写好的文件被 `unlink` 删除并报 `validation failed … rolled back`；现在 `exit` / `unavailable` / `timeout` 走 `warnings`，不参与回滚判定。
- 搜索：`glob` 含 `/` 且 `path` 不是 `.` 时，装有 `rg` 的默认路径静默返回空结果。`rg` 以工作区为 `cwd` 启动却按绝对路径搜索，`--glob` 是相对 `cwd` 匹配的，`find("deep/*.py", path="sub")`、`grep(needle, path="sub", glob="deep/*.py")` 命中 0 条，而 Python 回退引擎能找到——同一查询的结果取决于是否装了 `rg`，模型会把“没找到”当成事实；现在 glob 按搜索根锚定到 `cwd` 相对形式。
- 搜索：`{a,b}` 花括号展开是无限笛卡尔积。`_expand_braces` 递归展开每个组且没有上限，`{a,b}` 重复 20 次时一条 pattern 就能让 `find` 的 Python 回退挂住数分钟；现在超过 256 个变体时按字面量匹配。
- 搜索：`grep` 结果被行内换页符切断。sandbox 分支（即使 `sandbox.enabled=false` 也走）用 `str.splitlines()` 解析 `rg` 输出，它在 `\x0c`、U+2028 和孤立 CR 上也会断行，尾部片段因为没有 `path:N:` 前缀被当成噪声丢弃，`truncated` 仍为 `False`；现在只按 `\n` 分行并去掉 CR。
- 供应商：连接重试不受 `timeout_seconds` 约束。`_open` 的退避睡眠不计入预算，`timeout_seconds=1` 时退避合计 55.5 秒、11 次请求，默认 120 秒配置最坏约 275 秒（2.3 倍超时）；`Retry-After` 的等待同样可能超出。现在截止时间覆盖重试与状态重试的等待。
- 供应商：Anthropic 兼容网关用 `data: [DONE]` 收尾（而非 `message_stop`）时，已经收到 `stop_reason` 的完整回答被判为 `incomplete`，其工具调用被整组丢弃、写入错误工具结果。现在 `[DONE]` 在已报告停止原因时视为正常结束，未报告时仍按截断处理。

### 变更

- 版本号升级到 1.4.3。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema，升级不需要改代码。
- 可观察的行为变化（均为收紧或纠错）：`deny` 下 `env -S`/`--split-string`、`py`/`python` 装包、PowerShell `WebClient` 下载、UNC 路径现在被拒绝；`allowlist` 下 UNC 主机参与比对；审计记录中紧贴标志的凭据被脱敏；`write` 保留 BOM；校验器不可用不再回滚新文件；`grep` / `find` 的 `glob` 按搜索根匹配（此前返回空的查询现在能命中）；供应商重试在 `timeout_seconds` 内结束。

### 文档

- `README.md` 更新当前版本与 1.4.2 → 1.4.3 升级说明；`docs/configuration.md` 补充 `env -S`、`py`/`-mpip`、`WebClient` 与 UNC 的识别范围；`docs/architecture.md`、`docs/compatibility.md` 更新适用版本与 1.4.3 的兼容说明。

### 测试

- 新增回归测试：`env -S` / `--split-string` 的内联命令、`py` 启动器与 `-mpip` / `pip3`、`WebClient` 下载桩、UNC 检测与 `allowlist` 比对、紧贴标志的凭据脱敏（并保证端口映射不被脱敏）、`write` 的 BOM 保留、校验器不可用不删除新文件、非根 `path` 下的路径 glob（`find` 与 `grep` 各一条）、行内换页符、连接重试预算、Anthropic 的 `[DONE]` 收尾。

## 1.4.2 - 2026-11-06


### 修复

- 沙箱网络策略：内联命令取到段尾却保留了开头的引号，带尾随参数时 `sh -c "curl …" arg0`、`pwsh -Command "iwr …" x` 只看得到主机名，`deny` / `allowlist` 都放行；现在按词边界切片，主机前面的真实命令名能被识别。反方向的误判也一并修掉：引号内的整段命令不再被当成命令头，`bash -c "rm -f ./curl"`、`sh -c "cat /usr/bin/wget"` 不再被当成联网命令拒绝。
- 沙箱网络策略：PowerShell 的 `-ec` / `-e` / `-en` 等 `-EncodedCommand` 缩写按前缀识别并解码，`pwsh -ec <base64>` 不再绕过检查；嵌套层数超出预算改为 fail-closed；`npx` / `bunx` 与 `curl.cmd` / `wget.ps1` 这类 Windows 脚本名计入联网程序。
- 沙箱：审计日志补上 URL userinfo（`https://user:pass@host`）与 `net use /user:name password` 的脱敏，普通端口/路径不受影响；子进程读线程启动失败时也终止进程树，不再把仍在运行的命令留在临时目录被删之后；docker 后端拒绝 PowerShell 命令而不是交给 `/bin/sh` 静默误执行；`/status` 的拒绝计数改为同一把锁下的一次快照。
- 工具循环：`tools.max_parallel` / `subagent.max_parallel` 配成 1 时，一组相邻调用只执行第一个、其余既没执行也没有工具结果，下一轮请求因此把未配对的 tool_call 发给供应商；现在按顺序逐个执行。
- 文件：`edit` 保留 UTF-8 BOM，不再在改第 1 行时静默丢掉编码标记；拒绝写入 NUL 字节（否则会产出所有文件工具都读不了的文件）；被替换区间是没有尾随换行的最后一行时，补丁的行尾跟随文件风格而不是回退成 LF；未命中提示与校验预览按物理行编号。
- 会话：`--session` 指向用户自己的目录时不再每次追加就把该目录 `chmod 700`（只收紧本次创建的目录）；最后一行缺少换行的文件先补换行再追加，不再把两条事件粘成一行而整条丢失；含孤立代理对（`\udXXX`）的内容无法编码为 UTF-8 时转义写入，不再让这一次追加抛异常、把已经付费的回复丢掉。
- 渲染：行尾反斜杠不再吞掉换行导致后续所有行的块状态错位（Windows 路径后紧跟代码块时尤其明显）；`ESC` 加 intermediate 字节的转义（`tput sgr0` 的 `ESC ( B`）连同终止字节一起消费，不再漏出一个可见字符；流结束时挂起的缩进不再被丢弃；`//` 只在 token 边界处当作注释，带端口/路径的 URL 不再整段变成注释色。
- 供应商协议：Responses 的 `output_item.done` 通过 `output_keys` 归一化 key，省略 `id` 的重放不再为同一个调用开出第二份状态并把它执行两遍；`function_call_arguments.done` 接受对象形式的参数；Anthropic 的 `message_delta` 里 `input_tokens: 0` 之类的占位不再覆盖 `message_start` 报的输入计数。
- Shell：多行字符串里的 `<<WORD` 与 `#` 注释里的 `<<WORD` 不再被当成 bash heredoc 拒绝（引号状态跨行延续，`#` 后按注释跳过）；显式配置 `cmd.exe` 时直接报错，而不是用 `-c` 启动它（cmd 会打印横幅、退出 0、什么都不执行）。
- 搜索：`smart_case_ignore` 按转义对跳过，`\\D` 之类的字面量大写不会再被当成忽略大小写；`find` 的 `{a,b}.{py,txt}` 展开所有花括号组。
- HTTP / 网页 / 剪贴板 / 配置：预算在第一次尝试前就耗尽时报告超时，而不是 `after 0 attempts: None`；`content: null` 与 `title: null` 一样按空处理；Windows 剪贴板错误按控制台代码页解码；`import-pi` 派生的 `api_key_env` 只含 ASCII 且同名冲突时加序号；`config show` 不再把布尔项 `trust_env` 显示成 `<redacted>`；`save_settings` 回退到设置自身的 home，而不是默认目录。
- `/summary` 走 `dispatch` 写 `AGENTS.md`：`--read-only` 与 `tools.allow` 下会被拒绝，不再绕过工具策略。

### 变更

- 版本号升级到 1.4.2。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema，升级不需要改代码。
- 可观察的行为变化（均为收紧或纠错）：`edit` 拒绝 NUL 字节；未终止末行按文件主导换行补丁；显式配置 `cmd.exe` 作为 shell 直接报错；docker 后端拒绝 PowerShell 命令；`local` 基线下 `npx` / `bunx` 与 `curl.cmd` / `wget.ps1` 视为联网命令，超深嵌套命令按 fail-closed 处理；`/summary` 在 `--read-only` 或 `tools.allow` 未放行 `write` 时被拒绝；`save_settings` 未指定 `home` 时写入设置自身的 `home`。

### 文档

- `README.md` 更新当前版本与 1.4.1 → 1.4.2 升级说明，并补充 `shell.path` 指向 `cmd.exe` 会被拒绝的原因；`docs/configuration.md` 补充 `-EncodedCommand` 缩写、`npx` / Windows 脚本名与 docker 后端拒绝非 POSIX shell；`docs/architecture.md`、`docs/compatibility.md` 更新适用版本与 1.4.2 的兼容说明。

### 测试

- 新增回归测试：内联命令的头识别与误判、`-EncodedCommand` 缩写、`npx` / Windows 脚本名、审计脱敏、`max_parallel: 1` 的整组执行、`edit` 的 BOM / NUL / 未终止末行、会话目录权限 / 缺换行 / 孤立代理对、反斜杠换行与 intermediate 转义、Responses 的 `output_item.done` 与对象参数、Anthropic 的 `message_delta` 零值、heredoc 误判与 `cmd.exe` 拒绝、跨组花括号、转义反斜杠的 smart-case、`content: null`、预算已耗尽、`/summary` 的只读拒绝、`is_allowed` 的相对路径解析。
- 测试自身修正：`os.set_blocking` 降级用例改用 `patch.object(..., create=True)`。Windows + Python 3.11 上该属性本就不存在（正是用例要覆盖的场景），原来的写法在 `patch` 进入时就抛 `AttributeError`，导致 CI 在 3.11 / Windows 组合上失败。

## 1.4.1 - 2026-11-04

### 新增

- `read_range` 与 `append_file`：前者按行号读取显式窗口并带行号，后者在 EOF 追加（文件不存在时创建）并沿用既有换行风格，避免用 `edit` 猜文件尾部。两者都进入工具名集合与只读集合，`--read-only` / `tools.allow` 同样覆盖。
- `edit` 改为行号定位：传 `start_line`、`end_line`、`new_text`，`end_line = start_line - 1` 表示在该行前插入；行号与 `old_text` 同时出现按参数错误拒绝。`old_text` 保留为精确文本兜底，未命中时返回最相似的区间与 diff，超长相似片段会被截断。
- 写入后校验：`write` / `edit` / `append_file` 写入 Python 文件后运行 `py_compile`，装有 `ruff` 时再运行一次；出现新诊断就原子回滚并返回文件、行号与源码预览，改动前已存在的 lint 问题不阻塞无关编辑。
- `read` 报告检测到的 `line_ending`（`LF`、`CRLF`、`CR`、`none`），写入保留目标文件既有风格；混合换行文件按主导风格处理。
- PowerShell 下提前拒绝 bash heredoc 并给出改写提示；引号内与 PowerShell here-string 内的 `<<EOF` 不再误判，`<<\EOF` 仍识别。

### 修复

- 文件：EOF 没有尾随换行时插入不再与最后一行粘连；`replace_all` 累计行数；只读目标返回 `ToolError` 且不留临时文件；`write` / `edit` 不再意外保留 setuid/setgid 位；过长 `mkstemp` 临时名不再抛异常；`read` 恰好到达行长上限时不再误判截断；非 UTF-8 文件不再对请求范围外的字节误报。
- 配置：写盘只写用户改动的增量，不再把整套默认值固化进 `settings.json`，升级后新增默认值照常生效；软链接配置文件不再被原子写替换成普通文件；任意字符串里的 `${VAR}` 都会展开，未设置时点名变量；自定义 `headers` 与 `*env` 字段中的凭据在输出中脱敏；`import-pi` 不再覆盖内置供应商，覆盖时整条替换而非深合并，旧密钥不会残留；`vision` 补上尺寸校验，`web` / `vision` 继承父级认证头。
- 渲染：流末尾的无换行表格分隔符（`| --- |`）不再让 Markdown 渲染游标原地打转，行首分支加安全阀防止异常输入耗尽 CPU；`ThinkingRenderer` 写换行后同步重置 Markdown 状态，标题与代码块不再错乱；空列表项（`- `）不再吞掉换行；thinking 与正文交界处的外部换行不再重置代码块状态。
- 沙箱：重组 `sh -c` 等内联命令时保留分隔符，堵住网络策略绕过；解码 PowerShell `-EncodedCommand`（无法解码时 fail-closed）；折叠 `cmd` 的 caret 转义；`find -exec` 与进程启动器里的真实命令同样被检查；`curl --resolve` / `--connect-to` / `--proxy` / `--socks5*` / `-x` 的目标参与 `allowlist`；`WindowsApps\bash.exe` 不再被当作原生 shell；`grep` / `find` 的 glob 匹配器不再指数级回溯；`run_bounded_command` 在孙进程占住管道时也能按时退出；敏感文件名单补充 `.pypirc`、`.docker/config` 等，Windows 尾点/空格与 ADS 路径不再绕过；审计日志脱敏 `access_token=` 与 `-u user:pass`。
- 搜索：ripgrep 搜单个文件时补上 `--with-filename`，不再静默丢弃唯一匹配；结果路径里形如 `:数字` 的部分不再被当成截断；敏感路径过滤吃满读取窗口时扩大窗口重试；Python 回退支持 `{py,txt}` 与 `!*.py` 形式。
- 会话 / CLI / Agent：压缩重写时合并尾部的 `meta`，`/model` 的切换不会丢失；`--continue` 保留通过 `/model` 选定的 provider/model；压缩失败只在历史增长后重试；半行读取不再当作完整消息；Ctrl-C 取消未闭合的 bracketed paste。
- 协议 / 视觉：Chat 流式工具调用使用稀疏 index 时不再互相覆盖；Responses 的最终输出缺少 `arguments` 时回退到流式参数；`read_image` 使用字节检测出的真实 MIME 类型。
- `subagent`：PowerShell 子进程无法启动时返回 1，不再报告成功。
### 变更

- 版本号升级到 1.4.1。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- 工具 schema 变化：`edit` 的必填项从 `old_text` 改为 `new_text`（行号模式），新增 `read_range`、`append_file`，`read` 结果多出 `line_ending`。
- 可观察的行为变化：`edit` 默认按行号替换；写入因新增语法或 lint 诊断回滚；`settings.json` 只保存用户增量；`--read-only` 与只读集合包含 `read_range`。

### 文档

- README 工具表补充 `read_range`、`append_file`、行号 `edit` 与写入校验，升级指南增加 1.4.0 → 1.4.1；`docs/configuration.md` 补充增量写盘、凭据脱敏与沙箱内联命令解析；`docs/architecture.md`、`docs/compatibility.md` 更新适用版本与 1.4.1 的公开面。

### 测试

- 新增回归测试：行号 `edit` 的区间替换、插入、CRLF、越界提示与“行号 + `old_text`”拒绝，`read_range` / `append_file`、写入回滚（语法错误、ruff、既有 lint 不阻塞）、换行风格主导与 EOF 插入、配置增量写盘与 `${VAR}`、`import-pi` 整条覆盖、凭据脱敏、Markdown 死循环与 thinking 状态同步、沙箱内联/`EncodedCommand`/caret/代理目标、glob 线性、搜索单文件与窗口重试、会话压缩重写、Chat/Responses 流式工具调用、vision MIME 与 subagent 退出码。
## 1.4.0 - 2026-11-01

### 新增

- 只读模式与工具白名单：`--read-only` 只保留 `read`、`grep`、`find`、`read_image`、`web_search`、`web_fetch`；`tools.allow` 直接列出允许的工具名，两者取交集。被禁用的工具既不进入请求的 `tools` 数组，`ToolRuntime.dispatch` 也会拒绝调用（`tool 'write' is disabled by --read-only`），因此恢复的旧会话或忽略 schema 的供应商都绕不过去。`tools.allow` 里的未知名字按配置错误处理——与拼写错误取交集只会留下一个什么也做不了的 agent。`/status` 增加 `read_only` 与 `tools`。
- 相邻只读工具并发：同一轮里相邻的 `read` / `grep` / `find` / `read_image` / `web_search` / `web_fetch` 用同一个信号量并发执行（`tools.max_parallel`，默认 4），结果仍按请求顺序写回会话，活动行仍在主线程按请求顺序打印。与 `write` / `edit` / `shell` / `subagent` 相邻的只读调用保持串行，避免读到写了一半的文件。
- Anthropic prompt 缓存：供应商配置 `"prompt_cache": true` 时，在最后一个工具定义上打一个 `cache_control: {"type": "ephemeral"}` 断点，覆盖 system 提示与工具定义这一段静态前缀；没有工具时改标记 system 文本块。只打一个断点是为了避免同一段字节每轮写两份缓存。默认关闭，因为并非所有 Messages 兼容端点都接受该字段。缓存读取已经出现在 `usage.cached_tokens` 中。
- 会话压缩后重写：`compact` 事件本身携带完整的替换历史，追加到一个已经保存过该历史的文件里会把同一段内容存两遍。现在当文件至少是要保留状态的两倍大且超过 64 KiB 时，原子重写为「`meta` + 该事件」；大小增量与预期不符（例如另一个进程也在追加）时跳过。小会话保持纯追加。

### 修复

- 文件：`read` 此前静默用 `errors="replace"` 解码，非 UTF-8 文件（例如 GBK 或 UTF-16 文本）看起来是一次干净读取，随后 `edit` 却对同一个文件报 “not valid UTF-8 text”。现在先按严格 UTF-8 扫描请求范围，只有真的遇到非 UTF-8 字节时才退回替换解码，并在结果的 `warnings` 里说明内容有损、`edit` 会拒绝该文件；合法文件仍是单次扫描、不带该字段。UTF-8 BOM 现在会被去掉，不再作为第一行的 `\ufeff` 显示。

### 变更

- 版本号升级到 1.4.0。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema。
- 可观察的行为变化：`read` 对非 UTF-8 范围返回 `warnings` 并去掉 BOM；被白名单或 `--read-only` 禁用的工具不再出现在工具定义里、调用时报错；压缩后的大会话文件被重写成「meta + 压缩状态」；`/status` 多出 `read_only` 与 `tools` 两个字段。
- `tools.allow` 使用 `null`（默认）表示不限制；`--read-only` 与它的交集为空时按配置错误拒绝启动。

### 文档

- README 增加白名单/只读模式、只读并发、prompt 缓存、编码可见与会话重写说明，补充 `--read-only` 与 1.3.2 → 1.4.0 升级指南；`docs/configuration.md` 增加 `tools.allow`、`tools.max_parallel`、`prompt_cache` 与重写规则；`docs/architecture.md`、`docs/compatibility.md` 更新适用版本与 1.4.0 的公开面。

### 测试

- 新增回归测试：`read` 对非 UTF-8 内容的 `warnings` 与 BOM 处理、`tools.allow` / `--read-only` 的 dispatch 拒绝与未知工具名、只读工具组并发执行（barrier）、读写混合时保持串行、被禁用工具不出现在工具定义里、`--read-only` 的端到端拒绝、Anthropic 缓存的单断点与默认关闭、压缩后重写与小会话保持追加、`prompt_cache` 的 `${ENV}` 布尔转换与非法配置。

## 1.3.2 - 2026-11-01

### 修复

- 搜索：启用 ripgrep 时，敏感文件过滤用的是一份独立 glob 列表，规则比权威的 `is_sensitive_path` 窄：大小写敏感、缺少 `.env-` 前缀规则，导致 `read` 明确拒绝的 `.env-prod`、`KEY.PEM`、`Secrets` 仍会出现在 `grep` / `find` 结果里，同一份策略对读写和批量搜索给出相反结论。现在 `rg` 的每条输出都再经过一次路径策略过滤，截断标记与半行片段也不会再混进结果。
- 搜索：沙箱开启时，超过输出上限的搜索结果会按“首尾保留”截断，随后又被逐行解析，于是一行 `... <truncated N chars> ...` 和没有 `path:line:` 前缀的片段会作为“匹配”返回；Python 回退的 JSON 信封被截断时更会直接报 `search returned an invalid result`。搜索路径现在按上限多读一条、过滤非匹配行，Python 回退的输出预算按结果数放大。
- 搜索：Python 回退的 glob 用 `fnmatch`，`*` 会跨越 `/`，Windows 上还大小写不敏感：`find("src/*.py")` 会返回 `src/deep/nested.py`，`find("*.py")` 会匹配 `A.PY`，与 ripgrep 路径结果不一致。现在按 ripgrep 语义翻译 glob（`*` 不跨目录、`**/` 可匹配零层、大小写敏感），格式错误的字符组按字面量处理而不是抛异常。
- 搜索：`rg` 会读取 `RIPGREP_CONFIG_PATH` 指向的配置文件，其中的选项可以重新纳入被排除的敏感文件或改变 `--no-follow` 等行为；现在两处调用都带 `--no-config`。
- 文件：`write` 接受 NUL 字节并写成成功，随后 `read` 却以“binary files are not supported by read”拒绝同一个文件；现在 `write` 直接拒绝含 NUL 的内容。
- 文件：`edit` 以 `errors="strict"` 读取文件，非 UTF-8 文件抛出原始 `UnicodeDecodeError` 而不是工具错误；现在报 `file is not valid UTF-8 text`，且含 NUL 的文件按二进制拒绝。
- 协议：Chat / Responses 的 `normalize_usage` 只捕获 `TypeError` / `ValueError`，`JSON` 里的非有限数（`Infinity`、`1e400`）会抛 `OverflowError` 穿出 provider 层，交互会话带 traceback 退出；现在按“用量不可用”处理。空的 `usage` 对象也不再被当成“本轮零消耗”而清零已上报的用量。
- 协议：`Retry-After` 为 `nan` 时 `time.sleep` 抛 `ValueError`，以非 `ProviderError` 逃出请求层；现在非有限值回落到 1 秒。`web_tools` / `vision` 的 429/503 重试把剩余预算睡完后报 `failed after N attempts: None` 的问题也一并修正（上一版只修了预算已耗尽的分支）。
- 协议：SSE 正文以 UTF-8 BOM 开头时，三套解析器都会把第一个 `data:` 行当成未知字段丢弃；单事件流因此报“empty stream”，多事件流则丢掉首段正文或首个工具调用的 `id` / `name`。现在每个事件行都先去掉 BOM。
- 协议：非流式 Responses 请求被网关用 SSE 回答时，正文只认最后一个 `response.completed` 的 `output`：`output` 缺失会让已经打印的正文整轮失败，`output: []` 会返回空内容，SSE 里拼好的工具调用则被完全丢弃。现在以已流出的 delta 为准，并从事件里恢复工具调用、`finish_reason` 与 `usage`。
- 协议：Chat 流式解析在服务器复用 `index` 却给出新 `id` 时，会把两个工具调用合并成一个，`id` / `name` 被覆盖、参数被串接；现在视为新的调用。
- 协议：Responses 的会话历史条目不是对象、或 `role` 不是字符串时（手改过的 JSONL），载荷构造抛 `AttributeError`；现在跳过这类条目。Chat 侧的同类条目也只在 `role` 是字符串时才发送。
- 协议：`base_url` 带查询串（Azure OpenAI 的 `api-version`）时，端点拼接把路径加在 `?` 之后；现在路径与查询串分别拼接。非流式响应体的读取也纳入 `timeout_seconds` 的整体截止时间，此前只受单个 socket 读超时约束。
- Agent / CLI：恢复会话时，若会话记录的 provider 不在当前 `settings.json` 里（典型来源是 `--anthropic-env` 会话），会静默回退到默认 provider，把一套协议的对话历史发给另一套协议；现在直接报错并提示用 `--provider` 或 `--anthropic-env` 指定。
- CLI：`/compact` 与 `/new` 只捕获部分异常，会话文件写入失败（磁盘满、权限不足）会结束整个 REPL；现在报告错误并继续当前会话。`/new` 失败时保留原会话。
- Agent：最后一轮恰好是轮次上限、同时 provider 因 `length` / `content_filter` 等原因提前停止时，错误信息只报“Reached max turns”，真正的停止原因被降为后缀，已生成答案的预览也不再打印；现在优先报告 provider 的停止原因。
- Agent：压缩与 `/summary` 请求的 token 用量完全不计入统计，`--json` 的 `usage` / `session_usage` 和 `[usage]` 行长期少算一整段上下文的消耗；现在计入总量，但不影响主对话的压缩阈值。`[usage]` 行也不再在本轮用量为零时回退显示整个会话的累计值。
- Agent：`subagent` 并发执行时，`thread.start()` 失败（线程或内存压力）会以 `RuntimeError` 结束整轮，已启动的 worker 其结果无人接收；现在该槽位按工具错误返回，其余调用照常执行。
- 会话：`--session <id>` 只在当前工作区目录下查找，而 `minimalcode sessions` 会列出所有工作区的会话，于是列出来的 ID 常常“session not found”；现在先查当前工作区，再查整个会话目录。
- 渲染：一个推理块的全部内容都被 sanitizer 当作未完成的转义序列挂起时，`ThinkingRenderer.finish()` 提前返回而不清空状态，pending 会带进下一块推理，把整块内容吞掉或吃掉首字符；现在每个块结束都重置。孤立的 ESC 后紧跟换行或空格时，兜底逻辑会连同后一个字符一起删除，导致两行粘连；八位 C1 控制序列（`0x9B`、`0x9D` 等）此前只删引导字节、把 `31m`、`0;title` 之类的载荷当正文打印，现在整段消费。
- Shell：Windows 上 `shutil.which("bash")` 常命中 `C:\Windows\System32\bash.exe`（WSL 启动器），选中后命令实际在 Linux 命名空间里执行，Windows 路径和解释器全部失效；现在探测与显式 `shell.path` 都会识别并跳过它。`pwsh-preview` / `powershell-preview` 也按对应的 shell 类型处理，不再落到 `sh` 语义。
- 沙箱：`_Capture` 在超时分支可能与读取线程并发写入，快照可能拿到首尾不一致的中间态；现在读写串行化。POSIX 上从非主线程启动子进程时会跳过 `preexec_fn`（子 agent 并发路径），避免 fork 后死锁。
- 其它：`web_search` 对嵌套列表和对象不设上限，一条结果就能把整个响应塞进上下文；现在每层最多保留 32 项。macOS 剪贴板读取失败（Apple Events 被拒、脚本错误）被当成“没有图片”静默忽略；现在区分“无图片”和“读取失败”。`import-pi` 在供应商已存在且未加 `--overwrite` 时报“no compatible Pi providers found”；现在说明是已导入并提示 `--overwrite`。`localhost.` 与 `0.0.0.0` 未被识别为环回地址，会走环境代理；现在与 `127.0.0.1` 一致。

### 变更

- 版本号升级到 1.3.2。没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema，升级不需要改代码。
- 可观察的行为变化：`grep` / `find` 现在隐藏全部敏感路径（此前开启 ripgrep 时 `.env-prod`、`KEY.PEM`、`Secrets` 会漏出），同时不再受 `RIPGREP_CONFIG_PATH` 影响；`find` / `grep` 的 glob 按 ripgrep 语义匹配，`*` 不再跨目录、Windows 上不再忽略大小写；`write` 拒绝 NUL 字节；恢复会话时若记录的 provider 不在配置里会报错而不是换供应商；Windows 不再自动选用 WSL 的 `bash` 启动器；压缩与总结的用量计入统计。

### 测试

- 新增回归测试：非有限 usage 与非有限 `Retry-After`、BOM 开头的 SSE（三套协议）、Responses 非流式 SSE 的正文与工具调用、复用 `index` 的工具调用、空 usage 不清零、`responses` 输入过滤、带查询串的端点、非流式响应体的截止时间。
- 新增回归测试：ripgrep 结果经过路径策略过滤（敏感文件与截断标记）、`--no-config`、glob 不跨目录与大小写敏感、`write` 拒绝 NUL、`edit` 报告非 UTF-8、429 重试耗尽预算后的状态码。
- 新增回归测试：跨工作区的会话 ID 解析、未配置 provider 的会话被拒绝、压缩用量入账、最后一轮提前停止的原因优先级、空工具调用列表的 `null` 内容修复。
- 新增回归测试：推理块全挂起后重置、孤立 ESC 不吞换行、C1 控制序列、嵌套 web 结果上限、macOS 剪贴板失败、重复导入 `import-pi`、`localhost.` / `0.0.0.0` 的环回判定。

## 1.3.1 - 2026-10-31

### 修复

- 协议：Anthropic 非流式响应里的 `redacted_thinking` 块会把响应体变量覆盖成字符串，随后读取 `stop_reason` / `usage` 抛 `AttributeError`，整轮直接失败。思考块现在正常保留，并在工具调用轮继续回传。
- 协议：Responses 输出项的 `type` 不是字符串时（部分网关下发对象或数组），与已知类型集合比较会抛 `TypeError`；现在按未知类型忽略该条，其余输出照常解析。
- 协议：会话历史里的 `role` 或 `provider_content[].type` 不是字符串时（手改过的 JSONL），Anthropic 载荷构造抛 `TypeError`；现在跳过这类条目。
- 会话：`tool_calls[].function` 不是对象时，启动时的历史修复抛 `AttributeError`；现在按无工具名处理，照常补齐被中断的工具结果。
- 上下文压缩：一次很长的工具循环之后，最近的 user 边界可能就是上一次压缩产生的总结头，此时压缩会只总结自己的总结：历史长度不变、每轮重复一次总结请求，并逐步丢掉细节。现在只有“重写总结头”这一种边界被排除，其他能丢弃消息的边界照常使用（开头两条很大的消息仍会被总结掉）；总结内容覆盖被丢弃的全部消息，没有任何可行边界时不发请求。`/compact` 在这种情况会报出明确原因，而不是假装成功。
- 配置：`web_tools.trust_env` / `vision.trust_env` 没有参与 `${ENV}` 展开后的类型转换，`"${X}"` 展开出的 `"false"` 是字符串，`resolve_trust_env` 会静默忽略（代理设置失效）；现在与供应商级 `trust_env` 一样转换为布尔值，非法值直接报错。
- HTTP：`web_tools` / `vision` 的 429/503 在预算耗尽时无法安排重试，此前报 `request failed after 1 attempts: None` 并丢掉状态码；现在报出实际状态码和“没有剩余时间重试”。
- 搜索：`grep` 的两套 Python 回退把行尾换行符一起交给正则，`\s+$`、`[^0-9]$` 会匹配每一行，而 CRLF 文件里的 `needle$` 反而匹配不到；现在按行内容（不含行结束符）匹配，与 ripgrep 和 `--max-columns` 语义一致。
- 搜索：Python 回退在结果数恰好等于 `max_results` 时误报 `truncated: true`；现在多取一条才判定截断，与 ripgrep 和进程内引擎一致。
- 搜索：Python 回退的 glob 把 `**/` 当成至少一层目录，`find("pkg/**/*.py")` 会漏掉 `pkg/config.py` 并报告结果完整；现在同时尝试 `**/` 折叠为空的写法。
- 沙箱：按原始字符串切分命令时，引号内的 `|` / `;` 也会切断命令，`rg 'nc|netcat'`、`grep -E 'curl|wget'` 被当成联网命令拒绝；现在只在引号外切分。
- 沙箱：内联 shell 里的包装命令（`sh -c "sudo curl ..."`）此前只凭第一个 token 判断，真实客户端被 `sudo` 挡住；`busybox` / `toybox` 也补进前缀词。两者现在都能识别。
- CLI：stdout 读取端提前关闭（`minimalcode ... | head`）时按 0 退出。此前 Windows 把关闭的管道报成 `OSError: [Errno 22]`，打印 `error: [Errno 22] Invalid argument` 并以 2 退出；缓冲输出还会在解释器退出时再次 flush 失败，把退出码改成 120 并打印 `Exception ignored`。现在退出前统一 flush，失败时把标准流指向空设备，`--version`、`--help`、用法错误等由 argparse 退出的路径同样覆盖。
- CLI：`--home` 写在管理命令前面时（`minimalcode --home DIR sessions`）不再把命令词当成提示词发给模型——那会产生一次付费请求并可能执行工具。该写法现在与 `minimalcode sessions --home DIR` 等价；其他前置选项仍按提示词处理。
- 文档：修正 `minimalcode shell` 会打印探测失败原因的说法（只有在没有任何 shell 能启动时，原因才随 `ShellError` 一起报出），并记录 `keep_messages` 在一次长工具轮次中可能保留更少消息。

### 变更

- 版本号升级到 1.3.1。本次发布没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段、会话格式或工具 schema，升级不需要改代码。
- 可观察的行为变化只有两处，且都是修正错误行为：stdout 读取端提前关闭时按 0 退出（此前 Windows 上打印 `error: [Errno 22]` 并以 2 退出），以及 `--home` 写在管理命令前面时按管理命令执行（此前会把命令词当成提示词）。压缩边界的变化只影响“总结自己的总结”这种退化情况。

### 测试

- 新增回归测试：Anthropic 非流式 `redacted_thinking` 的保留与 `stop_reason` / `usage` 解析、非字符串 `role` 与块类型被跳过、Responses 非字符串输出项类型被忽略、非对象 `tool_calls[].function` 的历史修复、长工具循环后的压缩进度与总结覆盖范围。
- 新增回归测试：`web_tools` / `vision` 块内 `${ENV}` 布尔转换、429 预算耗尽的状态码报告、`$` 锚点与 CRLF 行匹配、恰好等于上限的 `truncated`、`pkg/**/*.py` 的零层目录匹配。
- 新增回归测试：引号内 `|` 不被当作命令分隔符、内联 shell 中的 `sudo curl` 与 `busybox wget` 仍被识别。
- 新增回归测试：`--home` 前置的管理命令与普通提示词的区分、stdout 管道提前关闭时的退出码与 stderr 静默，以及 `_reader_closed` / `_discard_standard_streams` 的管道判定。

## 1.3.0 - 2026-10-31

### 新增

- 交互模式支持多行输入：行尾写 `\` 继续录入下一行（`... ` 提示符），行尾 `\\` 表示字面反斜杠。多行消息作为一个整体发给模型，行间换行原样保留。
- 长文本可直接粘贴：交互模式启用终端 bracketed paste，粘贴块的换行不会逐行提交；终端不支持该协议时，改用缓冲探测把连续到达的行拼成一条消息（Windows 控制台走 `msvcrt.kbhit`，其他平台走 `select`）。`-p` 与管道输入仍是原样读取，不受影响。
- 交互模式支持从剪贴板粘贴图片：按终端的粘贴快捷键（Windows `Ctrl+V`、macOS `Cmd+V`、多数 Linux 终端 `Ctrl+Shift+V`）后再回车，MinimalCode 直接读取系统剪贴板里的 PNG 图片，不需要事先保存文件。空回车触发读取，随后可以输入配套问题；直接回车则由供应商 `vision` 配置的视觉模型生成描述，并作为同一条消息发给主模型。Windows 通过 PowerShell 读取剪贴板，macOS 走 `osascript`，Linux 优先 `wl-paste`、回退 `xclip`。剪贴板里没有图片时保持原来的空输入行为；读取失败、格式不支持或超过 `max_image_bytes` 时只报错，不结束会话。

### 修复

- HTTP：JSON API 客户端不再自动跟随重定向。307/308 会把完整请求体（对话、工具输出、图片 base64）重发到新地址，而 httpx2 只会删除 `Authorization`，`x-api-key` 与自定义认证头会保留；现在 3xx 直接报错并给出目标地址。`web_tools` / `vision` 补上 429/503 单次重试（含 `Retry-After`）。
- `/summary`：只剩单边标记时不再把标记之间的正文当作块内容删除；多个完整块归一为一个，孤立标记行按注释丢弃，正文原样保留。总结请求不再把系统提示词（含旧 `AGENTS.md`）喂回模型。
- 沙箱：子代理继承父进程的 `--sandbox`、后端、网络策略、允许根、允许主机、超时、输出上限与敏感文件开关；`--anthropic-env` 启动时子代理改用 `--anthropic-env` 重建供应商，而不是引用只存在于父进程内存的 `anthropic-env`。
- 沙箱：`grep` / `find` 在后端不可用时回退到进程内扫描，不再整体失败；进程内扫描对二进制行跳过，并用 30 秒 alarm 兜底灾难性正则。
- 沙箱：网络识别补齐 `sudo -u`、`sudo -E`、`timeout`、`env -i`、`nice -n`、`xargs`、`bash -lc`、`if/then` 等包装与控制结构；引号内的 `grep "git clone"`、`rg "pip install"` 不再被判定为联网。`allowed_hosts` 接受带端口或完整 URL 的条目。
- 沙箱：Docker 后端增加 daemon 探测（daemon 未运行不再报告可用）、`--name`，并在超时或 Ctrl-C 后 `docker kill` + `docker rm`，避免 docker 客户端被杀而容器继续运行；bwrap 增加真实可用性探测。超时清理会额外收集脱离进程组的子进程并直接 kill。
- 协议：Chat 空回复不再写入 `content: null`（严格服务端会拒绝，导致后续会话卡死），历史中的 null assistant 会在启动时修复。
- 协议：Anthropic 流式与非流式都保留并回放 `redacted_thinking`，扩展思考 + 工具调用可以继续；Responses 非流式请求遇到返回 SSE 的网关时正确解析；Chat 缺失 `index` 的 tool call 分片按 id 归并，整对象 arguments 不再覆盖已累积片段；`refusal` 内容按文本处理。
- 协议：`--anthropic-env -m model[1m]` 在构造客户端时剥离后缀并使用对应上下文窗口，不再把后缀发给服务端。
- 工具：`edit` 不再为单字符匹配枚举全部结果（`replace_all=False` 找到第二个匹配即停止，`replace_all=True` 改为流式替换）；修复 `read` 与 Python grep 在 CRLF 恰好被行长度上限切开时的行号漂移；`read` 检测 64KB 之后的 NUL；新建文件按 umask 而非 `mkstemp` 的 `0600`；文件与目录写入后 fsync。
- 工具：显式搜索被忽略的目录时，ripgrep 与 Python 回退使用同一套忽略规则；`find` 与进程内 grep 的 `truncated` 不再在恰好等于上限时误报；`activity` 对搜索路径做截断。
- 配置：`${ENV}` 展开后按字段重新转换为布尔/整数/浮点数，`stream: "${X}"` 且 `X=false` 不再被 `bool("false")` 当成真；`config set-model` 同步更新当前供应商的 `model`，`set-provider` 同步或提示模型；`import-pi` 为每个供应商保留自己的模型；`/model` 的凭据检测能识别未解析的 `${...}`。
- 会话：恢复会话时恢复记录的供应商与模型，`/model` 切换后写入会话 meta；会话追加 fsync 并收紧到 `0600`；配置目录统一 `0700`。
- 交互：粘贴结束标记之后的文本不再丢失，粘贴长度有上限；POSIX 上补读 `TextIOWrapper` 已缓冲的多行；Windows 用 `GetConsoleMode` 判断真实控制台，NUL 设备与重定向设备不再让 `kbhit()` 一直报告有输入。
- 其他：`BrokenPipeError` 安静退出（`minimalcode ... | head`）；Windows 控制台拒绝 VT 模式时禁用着色而不是打印原始 ANSI；POSIX 增加 `zsh` 候选、Windows 增加 Git Bash 候选；`requires-python` 限定为 `>=3.11,<3.14`。

### 变更

- 版本号升级到 1.3.0。本次发布没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段或会话格式；`minimalcode/clipboard.py` 与 `ClipboardError` 是新增模块和异常类型。
- 可观察的行为变化：JSON API 请求遇到 3xx 现在直接报错而不是跟随跳转；新建文件按进程 umask 创建（此前固定 `0600`）；`config set-model` 会同时更新当前供应商的 `model`；恢复会话时沿用会话记录的供应商与模型（显式 `--provider` / `--model` 仍然优先）；Chat 空回复不再写入 `content: null`。
- `requires-python` 收窄为 `>=3.11,<3.14`，与实际测试矩阵一致；Python 3.14 及更高版本不再被声明为兼容。

### 文档

- README 增加剪贴板图片粘贴说明、`clipboard.py` 目录项和 1.2 → 1.3 升级说明；`docs/compatibility.md` 增加 1.3.0 的兼容性与行为变化说明；`docs/architecture.md`、`docs/configuration.md` 更新适用版本与剪贴板模块。

### 测试

- 新增多行输入回归测试：`\` 续行拼接与提示符、`\\` 转义、bracketed paste 解包（含结束标记前的换行）、无标记粘贴的逐行缓冲拼接，以及交互循环把多行消息整体交给 Agent。
- 新增剪贴板图片回归测试：Windows base64 解码与无图片退出码、macOS AppleScript 十六进制解析、Linux 工具探测、平台分派、格式校验，以及交互循环中图像与问题合并、纯图片描述、空剪贴板、未启用 `vision` 和视觉调用失败时保留原消息。
- 新增缺陷回归测试：跨源 307 拒绝、`/summary` 不完整标记、单字符 `edit`、CRLF 长行行号、`sudo -u` / `timeout` 等网络识别与引号内文本不误报、后端不可用时搜索回退、子代理沙箱参数与 `--anthropic-env` 重建、Chat 空回复、Anthropic `redacted_thinking`、Responses SSE 网关、`${ENV}` 布尔转换、会话供应商恢复、粘贴结束标记之后的文本、未解析凭据占位符、单轮工具调用数量上限。

## 1.2.0 - 2026-10-30

### 新增

- 新增交互命令 `/model [供应商/模型]`：无参数时显示当前模型、内置供应商、各自的默认模型与密钥状态；给出 `供应商/模型`（如 `deepseek/deepseek-flash`）时切换当前会话的供应商和模型，不写回 `settings.json`。切换会重建供应商客户端、Web/视觉客户端和工具运行时，保留会话历史，子代理随之继承新的 `--provider` / `--model`；缺少对应 `XXX_API_KEY` 时保持原供应商并报出环境变量名。
- 内置供应商预设新增 `openai`（`OPENAI_API_KEY`）、`anthropic`（`ANTHROPIC_API_KEY`）、`google`（`GEMINI_API_KEY`）、`openrouter`（`OPENROUTER_API_KEY`）、`groq`（`GROQ_API_KEY`）、`mistral`（`MISTRAL_API_KEY`）、`xai`（`XAI_API_KEY`）、`moonshot`（`MOONSHOT_API_KEY`）、`zhipu`（`ZHIPUAI_API_KEY`）、`dashscope`（`DASHSCOPE_API_KEY`）、`siliconflow`（`SILICONFLOW_API_KEY`）、`together`（`TOGETHER_API_KEY`）、`fireworks`（`FIREWORKS_API_KEY`）、`perplexity`（`PERPLEXITY_API_KEY`）、`cerebras`（`CEREBRAS_API_KEY`）、`sambanova`（`SAMBANOVA_API_KEY`）、`nebius`（`NEBIUS_API_KEY`）、`deepinfra`（`DEEPINFRA_TOKEN`）、`novita`（`NOVITA_API_KEY`）、`cohere`（`COHERE_API_KEY`）、`github`（`GITHUB_TOKEN`）、`volcengine`（`ARK_API_KEY`）、`minimax`（`MINIMAX_API_KEY`）、`hunyuan`（`HUNYUAN_API_KEY`）、`qianfan`（`QIANFAN_API_KEY`）、`modelscope`（`MODELSCOPE_API_KEY`）、`baichuan`（`BAICHUAN_API_KEY`）、`yi`（`YI_API_KEY`）、`stepfun`（`STEP_API_KEY`）、`spark`（`SPARK_API_PASSWORD`）、`ppio`（`PPIO_API_KEY`），以及本地 `ollama`、`lmstudio`、`vllm`（无需密钥）。预设只绑定端点和密钥变量，不猜模型 ID；本地三家的 `context_window` 取保守的 `32768`。
- 新增 `--anthropic-env`：直接读取 Claude Code 风格的 `ANTHROPIC_*` / `CLAUDE_CODE_*` 环境变量启动 Anthropic Messages 协议，不读写 `settings.json`，普通启动仍走文件配置。支持 `ANTHROPIC_BASE_URL`、`ANTHROPIC_AUTH_TOKEN`（`Authorization: Bearer`）、`ANTHROPIC_API_KEY`（`x-api-key`）、`ANTHROPIC_MODEL`（回退 `ANTHROPIC_DEFAULT_SONNET_MODEL`）、`CLAUDE_CODE_EFFORT_LEVEL`、`CLAUDE_CODE_AUTO_COMPACT_WINDOW`，以及扩展项 `ANTHROPIC_CONTEXT_WINDOW`、`ANTHROPIC_MAX_TOKENS`。模型名里的 `[1m]` / `[200k]` 后缀用于选择上下文窗口并在发送前去掉；该参数与 `--provider` 互斥。
- 新增 `anthropic_messages` 供应商协议，可直接接入 Anthropic Messages API 及其兼容实现。请求会拆分 system 文本、把历史消息转换为 content blocks、把 OpenAI 风格的工具定义转换为 `name` / `description` / `input_schema`，并把连续的工具结果合并为一条 user 消息且保证 `tool_result` 位于文本之前。
- 新增内置 `deepseek-anthropic` 预设，指向 `https://api.deepseek.com/anthropic`，复用 `DEEPSEEK_API_KEY`。
- 新增 Anthropic 流式解析：`message_start`、content block 的 text/thinking/tool_use 增量、`message_delta` 的 stop reason 与累计 usage、`message_stop`、错误事件，以及未收到 `message_stop` 时标记为 `incomplete`。
- Anthropic 思考模式下，工具调用轮的 thinking 块（含 signature）会保存在 assistant 消息的 `provider_content` 中并在下一轮原样回传；已完成的回答不保留思考块。Chat 请求会剥离该字段，避免切换协议后把 Anthropic 私有字段发给 OpenAI 兼容服务。
- 供应商配置新增 `max_tokens`（Anthropic 默认 `8192`）。`send_reasoning_effort: true` 时按思考等级发送 `thinking`，`none` 发送 `{"type":"disabled"}`。

### 变更

- 版本号升级到 1.2.0。本次发布没有删除任何公开 `__all__` 名字、CLI 参数、配置键、JSON 输出字段或会话格式；公开面的变化全部是新增。
- `/new` 改为复用当前活动的供应商与模型，而不是启动时的那一份。切换模型后新建会话不会退回旧模型，同时清零上一会话的累计用量。

### 文档

- README 增加“内置供应商预设”表、`/model` 用法和 1.1 → 1.2 升级说明；`docs/configuration.md` 记录预设、密钥变量和区域端点覆盖方式；`docs/compatibility.md` 增加 1.2.0 的兼容性说明。

### 测试

- 新增 `/model` 回归测试：切换后活动供应商、模型和工具运行时同步更新，旧客户端关闭，会话历史保留；密钥缺失时保持原供应商并报出 `OPENAI_API_KEY`；非法选择器（未知供应商、无默认模型的供应商、空模型）不会改动当前运行时；`/new` 使用切换后的模型。
- 新增内置供应商预设测试：逐个断言 `api_key_env` 指向对应厂商的环境变量，本地三家不要求密钥且指向环回地址；并按真实配置构造客户端，断言 36 个预设的 `_endpoint()` 都拼出完整的 `/chat/completions`、`/responses` 或 `/messages` 地址。
- 新增 Anthropic 协议回归测试：非流式载荷、header 与用量归一化，工具定义转换，工具结果合并及 `is_error`，流式 text/thinking/tool_use 分片，thinking signature 回传，SSE 错误，缺少 `message_stop`，端点推导，`provider_content` 不完整时回退到 `tool_calls`，`thinking: none`，以及 Chat 对 `provider_content` 的剥离。
- 新增 Anthropic 端到端测试：本地 HTTP 服务以 SSE 返回 thinking + `tool_use`，验证真实文件写入、第二轮请求里 thinking 块（含 signature）按原样回传、`tool_result` 位于 user 消息首位，以及 CLI 的 JSON 输出。
- 配置测试覆盖 `anthropic_messages` 协议与非法 `max_tokens`。
- 新增 `--anthropic-env` 回归测试：环境变量合成供应商、Bearer 与 `x-api-key` 两种凭据、`[1m]` 后缀与窗口换算、`CLAUDE_CODE_*` 覆盖、非法数值报错、`--provider` 互斥，以及 CLI 运行时 `settings.json` 逐字节不变。

## 1.1.0 - 2026-10-29

### 新增

- 新增交互命令 `/summary`：把当前会话（系统提示与全部消息）交给模型总结成仓库笔记，写入工作区 `AGENTS.md`。文件不存在时创建；已存在时只改写 `<!-- minimalcode:summary:start -->` / `<!-- minimalcode:summary:end -->` 之间的标记块，标记块外的内容逐字保留，重复执行是替换而不是追加，并沿用原文件的换行符。写入路径仍经沙箱解析，符号链接指到工作区外或命中敏感文件时拒绝写入；读到非 UTF-8 内容时不动原文件。总结内容不进入会话历史，该文件在下次运行时作为仓库指令载入。
- 每次运行开始前重新读取全局与项目级 `AGENTS.md` / `CLAUDE.md`（文件不存在则跳过），而不是在进程启动时缓存一次。`/summary` 写入的新内容、以及外部编辑器在会话期间改动的规则，都会在下一轮生效；同一轮内的多次模型请求仍复用同一份系统提示，避免工具中途改写规则导致上下文前后不一致。

### 变更

- 供应商返回的思考内容现在会显示：Chat 的 `reasoning_content`/`reasoning` 增量与 Responses 的 reasoning summary 事件/条目都会实时输出，样式取自 Markdown 六级标题（调色板 `h6`）。思考内容仅用于显示，不进入 assistant 消息、会话文件或 `--json`；无 ANSI 支持时（重定向输出、`--json`、`NO_COLOR`、`--no-highlight`）不输出。

### 测试

- 新增回归测试：Chat 流式与非流式的思考内容解析、Responses reasoning summary 增量与 reasoning 条目回退、同一段思考不重复输出、agent 的 h6 样式渲染及无 ANSI 时不输出。
- 新增回归测试：`AGENTS.md` 合并（新建、追加、替换标记块、CRLF 保留、模型回显标记不嵌套）、`/summary` 写入文件与失败后会话继续、空总结被拒绝且不落盘。
- 新增回归测试：每次运行重建系统提示、运行间改动 `AGENTS.md` / `CLAUDE.md` 在下一轮生效，以及没有规则文件时照常开始。

## 1.0.0 - 2026-10-28

首个稳定版本。从 1.0.0 起，1.x 系列保持 CLI 参数、配置键、JSON 输出字段、
会话格式，以及 `minimalcode.tools`、`minimalcode.sandbox`、
`minimalcode.provider`、`minimalcode.highlight` 四个包的 `__all__` 公开面兼容；
内部模块与私有 helper 仍可能移动，迁移方式见
[docs/compatibility.md](docs/compatibility.md)。

### 破坏性变更

- `--json` 的 `usage` 从会话累计值改为本次运行的用量，累计值移到 `session_usage`，并新增 `usage_estimated`。按旧语义读取 `usage` 的脚本需要改用 `session_usage`。
- `import-pi` 不再默认把 Pi 里的 API key 复制进 `settings.json`：默认写入指向环境变量的 `api_key_env`，需要复制时显式加 `--secrets`。

### 修复

- 本机供应商被环境代理劫持：三个 HTTP 客户端都继承 `trust_env`，`base_url` 指向环回地址时请求会被 Clash 之类的系统代理接管，`python -m unittest discover -s tests` 在配置了代理的机器上直接返回 502。新增 `minimalcode/httpclient.py` 统一客户端构造：环回地址和显式注入的 transport 默认不读环境代理，可用 `trust_env` 覆盖。三份重复的 header 构造与连接重试合并到这里，`vision` 因此获得与 Web 工具相同的重试。
- `--session <path>` 会把任意文件当成会话并追加 JSONL（`minimalcode --session README.md "hi"` 会污染 README）：现在只接受 `.jsonl` 文件；会话文件里记录的 workspace 只有在该文件位于 `sessions/` 目录下时才被信任，避免任意 JSONL 把工具根目录指到别处。
- token 估算按 `len(text) // 4` 计算，中文内容约少算 4 倍，而它同时是压缩阈值和无 usage 时的唯一数据源。现在按字符宽度加权（CJK/emoji 约 1 token/字符），估算结果在 CLI 标注 `(estimated)`，`--json` 里是 `usage_estimated`。
- 网络策略把命令里所有 token 都当作可执行名，`rg curl`、`git log --grep=curl`、`grep -c curl file` 都会被判定为联网命令而拒绝。现在只检查命令位置（含管道、`sudo`、`VAR=1` 前缀和 `pwsh -Command` / `bash -c` 的内联命令），同时仍能识别这些形式中的真实网络命令。
- 基准报告在只有 MinimalCode 运行时仍输出 `Pi 0/0` 对比表格，读起来像对比结果。现在只列出实际运行过的 agent，缺少 Pi 时明确写“未运行”，并按新格式重新生成了 2026-10-26 的结果文件。

### 变更

- 删除 `minimalcode.shell._prefix_command` 兼容别名，与 0.7 起“不为内部名字保留兼容层”的约定一致。
- 清理本地 `build/` 与 `minimalcode.egg-info/` 残留。
- 版本号升级到 1.0.0。公开 `__all__`、CLI 参数和配置键与 0.8.0 一致；行为变化见“破坏性变更”和上文的修复项。
- 开发工具升级到 `ruff==0.17.3`，现有检查与格式化结果不变。
- CI 增加 wheel 构建，并校验包内 `defaults.json` 确实进入 wheel，避免 1.0 的打包元数据或包数据回归。

### 测试

- 新增 `tests/test_httpclient.py`：环回地址绕过环境代理、注入的 transport 不被代理映射遮蔽、退避上限。
- 新增回归测试：非 `.jsonl` 会话文件被拒绝、会话记录的外部 workspace 不被信任、命令参数中的网络命令名不误报、CJK 与 ASCII 的估算差异、无 usage 时的估算标记、vision 连接重试、`--json` 的 usage 字段。
- 修复共享 runner 上超时测试的偶发失败：pwsh 在当前 1 秒窗口内还没启动完时，部分输出断言会看到空 stdout；现在先用 1 秒、再用 4 秒窗口重试，启动延迟不再被误判为输出丢失。

## 0.8.0 - 2026-10-26

### 变更

- 为 `tools`、`sandbox`、`provider`、`highlight` 四个包补齐包级 docstring：每个包说明它解决什么问题、`__all__` 里的公开名字、与相邻包的分工边界，以及必须遵守的不变量。
- `provider` 与 `highlight` 的实现补齐「为什么」注释：重试预算与退避、`Retry-After` 的上下界、流式工具调用分片累积、Responses 的 `item_id`/`output_index` 双寻址、增量渲染器为何要暂扣不完整标记、终端转义序列的识别与上限。
- `provider.responses` 的 arguments 合并规则抽成具名 helper `merge_arguments`，`update_call` 与 `function_call_arguments.done` 共用同一份实现；行为不变。
- `provider.transport` 的重试计数器改名为 `connection_failures`，并注明状态重试不计入连接预算。
- 版本号升级到 0.8.0。

### 测试

- 新增供应商重试策略测试：429/503 只重试一次、`Retry-After` 的 0.2 秒下界与 5 秒上界、无法解析的 `Retry-After` 回退 1 秒、5xx 不重试，以及连接预算耗尽后状态重试仍然可用（单次调用最多 `_CONNECTION_ATTEMPTS + 1` 个请求）。

本版本没有 CLI、配置或工具行为变化；`__all__` 公开面与 0.7.0 一致。

## 0.7.0 - 2026-10-26

### 破坏性变更

- 移除拆包过程中临时保留的 facade 兼容属性（原计划 0.7.0 移除，实际在发布前删除）。`minimalcode.tools`、`minimalcode.sandbox`、`minimalcode.provider`、`minimalcode.highlight` 现在只导出各自 `__all__` 中的公开名称；访问拆分前的其他名字会直接抛 `AttributeError`，不再经过 `__getattr__` 回退，也不再发出 `DeprecationWarning`。
- 旧的 patch 目标不再改变实现。`unittest.mock.patch("minimalcode.tools.shutil.which")`、`minimalcode.provider.time.sleep`、`minimalcode.highlight._supports_color` 等必须改为实际查找该名字的模块，例如 `minimalcode.tools.search_tools.shutil.which`、`minimalcode.provider.transport.time.sleep`、`minimalcode.highlight.color._supports_color`。
- 私有 helper 改为从定义它的子模块导入，例如 `minimalcode.tools.search.run_python_grep`、`minimalcode.sandbox.execution._posix_limits`、`minimalcode.highlight.palette._PALETTES`。完整的导入与 patch 对照表见 [docs/compatibility.md](docs/compatibility.md)。

### 变更

- 将 `tools.py`、`sandbox.py`、`provider.py`、`highlight.py` 拆分为同名包：`tools/`（schema、文件、搜索、进程、远程工具、参数校验、分派）、`sandbox/`（策略、敏感路径、网络、后端、执行、审计、入口）、`provider/`（客户端、Chat、Responses、传输、公共解析、类型、工厂）、`highlight/`（Markdown 状态机、代码着色、终端清理、颜色探测、调色板）。
- 测试中的 patch 目标全部迁移到实现模块，并新增 `tests/test_package_surface.py` 锁定 `__all__` 公开面、防止兼容回退重新出现。
- README 的项目结构与开发命令、`docs/architecture.md` 的模块与包布局、`docs/configuration.md` 的版本说明按 0.7.0 更新；`docs/compatibility.md` 重写为 0.6 → 0.7 的迁移指南。
- 版本号升级到 0.7.0。
- 沙箱执行层默认关闭（默认等价 `--no-sandbox`）：`sandbox.enabled` 与 `minimalcode/defaults.json` 的默认值改为 `false`，需要时用 `--sandbox` 开启。文件工具的工作区约束与敏感文件过滤不受影响，仍然始终生效。
- 任意 `--sandbox-*` 调优参数会隐式开启执行层，避免 `--sandbox-timeout 30` 之类的参数成为静默无效项；显式的 `--no-sandbox` 优先。执行层关闭时 `subagent` 只受 `subagent.timeout_seconds` 约束。
- `should_compact` 优先使用供应商返回的 prompt token 数，不再每轮序列化整个历史。

### 修复

- 修复 `--no-sandbox` 同时放开了工作区约束和敏感文件过滤的 fail-open 问题：`sandbox.enabled=false` 现在只关闭执行层（后端包装、网络策略、子进程资源限制），文件工具仍受允许根、符号链接逃逸检查和敏感文件策略约束，工作区外的读写需要使用 `tools.allow_outside_workspace`。
- 修复 `subagent.timeout_seconds` 被 `sandbox.timeout_seconds` 静默截断到 120 秒的问题：构造工具时就按策略上限收敛，工具结果返回实际生效的 `timeout_seconds`，原因写入沙箱 notes 并可在 `minimalcode sandbox` / `/status` 中看到。
- 修复超长行导致行号错位的问题：`read` 的 Python 搜索后备实现（子进程与内联两套）现在按物理行计数，超过单行上限的行会先消费剩余片段再继续，`read(start_line=...)` 不再返回被切成多行的片段。
- 修复 `docker` 后端在 Windows 上被报告为可用却必然失败的问题（Docker Desktop 无法消费 `C:\ws:C:\ws` 形式挂载），并在 POSIX 上以当前 `uid:gid` 运行容器，避免工作区出现 root 属主文件。
- 修复 `local` 网络策略把只读的 `python -m pip show/list`、`pip --version` 误判为联网命令的问题：只有 `install`、`download`、`search`、`index` 等子命令会被拒绝。
- 修复工具历史修复逻辑：孤立的 `tool` 消息和重复的 `tool_call_id` 结果会被丢弃，避免严格供应商直接 400；工具处理函数抛出非预期异常时也转为工具错误结果，不再中断整轮并让用户消息悬空。
- 修复上下文压缩在历史缺少 `user` 消息时永远无法推进的问题：新增回退边界，保证保留的尾部不以孤立的工具结果开头。
- 修复 `subagent`/`init` 等管理命令与提示词冲突的问题：命令行出现 `--` 时不再按子命令解析，`minimalcode -- init` 发送提示词 `init`。
- 修复供应商在拿到响应前断开（`provider network error: Server disconnected without sending a response.`）时只重试一次的问题：现在重试 10 次，退避从 0.5 秒翻倍到最多 8 秒；已经开始输出的流式中断仍不重试，避免重复输出或重复计费。重试提示写入工具活动流，`--quiet` / `--json` 下保持静默。

## 0.6.0 - 2026-10-25

### 新增

- 新增可配置、fail-closed 的沙箱执行层（`minimalcode/sandbox.py`）。所有 shell/subagent 命令、文件读写和搜索现在都经过 `SandboxRunner`：工作区限定的允许根（含符号链接逃逸检查）、敏感文件拦截、默认禁网（可选主机白名单）、超时/输出/资源上限、每条命令的临时目录用后必定清理，以及拒绝原因审计。后端可插拔：跨平台的 `local` 基线由策略加 POSIX rlimit 组成，`bwrap`、`firejail`、`sandbox-exec`、`docker` 均为可选且不是强依赖；显式选择但不可用的后端会拒绝执行而不是降级。新增配置：`sandbox.enabled`、`sandbox.backend`、`sandbox.allowed_roots`、`sandbox.network_policy`、`sandbox.allowed_hosts`、`sandbox.timeout_seconds`、`sandbox.max_output_chars`、`sandbox.allow_sensitive_files`、`sandbox.max_memory_mb`、`sandbox.max_processes`、`sandbox.docker_image`；新增 CLI 参数 `--sandbox/--no-sandbox`、`--sandbox-backend`、`--sandbox-root`、`--sandbox-network`、`--sandbox-allow-host`、`--sandbox-timeout`、`--sandbox-max-output`、`--sandbox-allow-sensitive`；新增 `minimalcode sandbox` 命令。
- 新增 `max` 推理强度档位：最高一级，按原样转发为 `reasoning_effort`（Chat）/ `reasoning.effort`（Responses），`--thinking`、`thinking` 和 `/effort` 均接受该值，`/effort` 因此在 0.4.0 的七个档位之上多了第八级。
- 版本号升级到 0.6.0。

### 变更

- 系统提示词每个 agent 只构建一次，而不是每轮模型调用一次，`SYSTEM.md`/`AGENTS.md` 不再每次往返都重新读取。
- shell 命令通过有界的内存流捕获输出，因此超时命令即使还有后台子进程存活，也能返回已有部分输出，而不会阻塞或耗尽内存/磁盘。
- Web 搜索结果现在会被规范化：非对象条目被丢弃，数量受 `max_count` 限制，过长的 `content`/`text`/`snippet` 字段按 `max_content_chars` 截断。
- `write` 改为执行 `tools.max_file_bytes`，不再使用无关的 `max_file_chars * 8` 启发式。
- 配置的 `max_results` 超过工具硬上限时会被收敛到上限，而不是在默认限制下被静默忽略。
- 项目改用 Apache License 2.0：`LICENSE` 保存完整文本，`pyproject.toml` 声明 `license = "Apache-2.0"` 与 `license-files`，构建 wheel 或 sdist 需要 setuptools 77 或更新版本。

### 修复

- 流式响应如果在缺少 `finish_reason` 或 `[DONE]` 的情况下结束，现在会被报告为未完成，而不是当作成功的截断答复；未完成的工具调用不会被执行。
- 来自模型、shell 和错误信息的不受信输出在写入终端前会移除终端转义序列，包括被拆分到多个流式 delta 中的序列。
- 解析后位于其声明目录之外的项目指令文件（例如被符号链接的 `AGENTS.md`）会被忽略，而不再注入系统提示词。
- 非法的 `thinking` 取值以及格式错误的供应商 `protocol`/`base_url`/数值/布尔配置会在加载配置时被拒绝，而不是稍后或在子 agent 中失败；非有限值（`Infinity`）同样被拒绝，而不是抛出 `OverflowError`。
- `/effort` 现在会同步更新工具运行时而不只是 provider，因此 subagent 使用选定的推理强度。
- `web_search` 会遵循请求的/默认的结果数量，而不只是 `max_count`；供应商返回的所有字符串字段（包括标题和 URL）都受长度限制。
- `edit` 会对结果文件执行 `tools.max_file_bytes`，而不只是检查原文件。
- Python 版 `grep` 回退使用 smart-case、跳过相同的忽略目录、截断超长行，并在超时限制下运行，因此灾难性正则不会挂死 agent；`**/*.py` 这类递归 glob 在 `grep` 与 `find` 两条路径上判断一致，回退还会跳过大于 `tools.max_file_bytes` 的文件。
- `grep`/`find` 只读取所需数量的结果行；`read` 限制单行内存占用，并在 `start_line` 超出文件末尾时报告，而不是返回虚假的行范围。
- shell 输出改用有界捕获而不是无上限的临时文件；缺少 `taskkill` 或按下 Ctrl-C 时，不再遗留仍在运行的进程树，也不会在超时路径上抛异常。
- 压缩（compaction）转录按模型窗口大小裁剪；总结答复的 finish reason 不完整时不再允许替换历史记录。
- 缺少元数据的会话文件现在默认使用请求的工作区，而不是在 sessions 目录里运行工具。
- `config` 会拒绝多余的位置参数，而不是静默忽略。
- 供应商 POST 只在连接失败和限流/服务不可用时重试，避免读取中断后产生重复工作。
- 修复 Linux 上启用沙箱后 PowerShell 7 报 `Out of memory` 的问题：`sandbox.max_memory_mb` 的默认值从 `2048` 改为 `0`（关闭）。`RLIMIT_AS` 限制的是进程预留的地址空间而不是实际占用，.NET（pwsh）、JVM 和 Go 子进程在 2 GB 上限下会在真正运行前中止；需要该限制时仍可显式配置。
- 修复 shell 探测只检查可执行文件是否存在、不检查能否启动的问题：`detect_shell` 现在先用一条 `exit 0` 验证候选 shell，`pwsh` 因缺少 libicu 或无法预留内存而崩溃时会回退到 `bash`/`sh`（Windows 回退到 `powershell`），`ShellError` 会带上每个候选的失败原因；显式配置的 `shell.path` 启动失败会直接报错而不是静默换 shell。探测结果按可执行文件缓存，每个进程只付一次启动开销。
- 修复 `subagent` 端到端测试在 shell 不可用时只观察到 2 次供应商请求的问题：断言现在会附带父进程收到的工具结果，便于定位子进程失败原因；环境完全没有可用 shell 时改为跳过。

## 0.5.0 - 2026-10-25

### 变更

- HTTP 层从 `httpx` 迁移到 `httpx2`——由 Pydantic 维护的 `httpx` 延续版本，公共 API 保持一致。`httpx2` 现在是唯一的运行时依赖，provider、web 和 vision 客户端全部改用 `httpx2.Client` / `httpx2.Response`。
- 放弃 Python 3.10 支持：`httpx2` 要求 Python 3.11+，因此 `requires-python` 改为 `>=3.11`，CI 矩阵从 3.11 开始，Ruff 目标为 `py311`。
- TLS 校验改用操作系统信任库，而不是 `certifi` 的证书包（这也是 `httpx2` 的默认行为）。`SSL_CERT_FILE` / `SSL_CERT_DIR` 和显式的 `verify=` 仍然优先。
- 格式化器固定到 `ruff==0.17.3` 并按 0.17 的规则重新格式化。

### 修复

- 修复超时 shell 命令遗留子进程的问题：超时现在会杀掉整个进程树（Windows 使用 `taskkill /T`，其他平台使用子进程所在的进程组），而不只是直接 shell 进程，因此被遗弃的测试运行器不会再持续占满 CPU。超时的 `subagent` 提示词同样改为从文件而非管道读取。

### 文档

- `read_image` 的文档改为供应商无关：只要供应商配置了 `vision` 块，任何 OpenAI 兼容端点都能获得该工具，不受供应商自身 `protocol` 限制。

## 0.4.0 - 2026-10-25

### 新增

- 新增 `subagent` 工具：agent 可以通过配置的 shell 启动一个全新的 `minimalcode -p` 子进程并使用它的最终答复，适合代码审查、广度分析和独立验证。任务正文通过 stdin 传入，子进程继承 `--home`、供应商、模型、推理强度和工作区，嵌套层数由 `subagent.max_depth`（默认 `2`，通过 `MINIMALCODE_SUBAGENT_DEPTH` 记录）限制。新增配置：`subagent.enabled`、`subagent.max_depth`、`subagent.max_turns`、`subagent.timeout_seconds`。
- 新增 `/effort` 交互命令，无需重启即可查看或切换推理强度（`none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`ultra`；`max` 到 0.6.0 才加入）；`none` 关闭思考，`/status` 会显示当前强度。
- 新增 `read_image` 工具：本地 JPEG/PNG/GIF/WebP 图片发送给供应商的视觉模型，返回文字描述或对问题的回答。该工具由供应商的 `vision` 配置块启用，对 DeepSeek 默认开启，并保持在工作区内。
- 单次任务的默认模型/工具循环上限从 50 提升到 1000 轮。
- 新增交互式终端的流式 Markdown 与 README 渲染。
- 未闭合的粗体、斜体、删除线、行内代码和链接文本会立即渲染，遵循 Streamdown/remend 风格的不完整块处理。
- 链接渲染为 `label (url)`，方便在终端中点击。
- 新增深色/浅色调色板、`--no-highlight` 和 `NO_COLOR` 支持，同时保持 JSON 与重定向输出为纯文本。
- shell 工具活动现在会显示命令退出码、stdout 和 stderr，除非处于静默或 JSON 输出模式。
- `[shell]`、`[read]` 等工具活动标签在支持 ANSI 的终端上显示为绿色。
- 分隔线（`---`、`***`、`___`）会被高亮，而不再被当作强调标记吞掉。

### 变更

- shell 工具活动会把 stdout/stderr 裁剪为首尾各若干行，长命令不再刷屏；模型仍会收到完整输出。
- 不再打印标题标记：`## Title` 只输出蓝色样式的标题文字，与粗体、斜体去掉分隔符的行为一致。
- 无论是否安装 `ripgrep`，`grep` 和 `find` 现在都会跳过相同的忽略目录（`.git`、`node_modules`、`build`、`dist`、各类缓存和虚拟环境）。
- 当前启用的供应商中未解析的 `${VAR}` 占位符现在会抛出指明变量名的配置错误，而不再作为字面文本发给供应商。
- `web_fetch` 接受供应商返回的 `null` 标题，只拒绝非字符串标题。
- 当 Pi 只有 `models.json` 而没有 `settings.json` 时，`import-pi` 也能正常工作。
- `config show` 不再把 `max_tokens`、`prompt_tokens`、`tokenizer` 等 token 预算和计数器当作敏感字段打码，而 `access_token` 这类键仍然隐藏。
- 会话检索按文件修改时间排序，`--continue` 因此选到最近写入的会话，而不是文件名最大的那个。
- 代码按 `ruff format` 统一格式。

### 修复

- 修复单行超过 `max_file_chars` 时 `read` 返回空内容的问题；现在会返回该超长行的前缀并标记 `truncated`。
- 修复 `edit` 会重写整个文件的行尾、以及 `old_text` 使用 LF 时在 CRLF 文件上匹配失败的问题；现在只重写匹配到的片段。
- 修复 Markdown 渲染在深度缩进行上卡住的问题：每个 delta 从上一个结束的位置继续扫描，而不是重新扫描行前缀。
- 缩进的闭合围栏现在会结束代码块，因此列表项中嵌套围栏之后的二级标题和其他 Markdown 会正常渲染，而不再被当作代码内容。
- Markdown 渲染不再丢弃答复末尾的反斜杠。
- 当 `#` 标记被拆分到多个流式 delta 时，`##` 和 `###` 标题不会再被渲染成更低级别的标题。
- `write` 和 `edit` 保留已有文件的权限位，而不再替换为 `0600`；新建文件仍使用 `0600`。
- 非法的工具参数会在分发前被检测出来，处理函数抛出的 `TypeError` 不再被误报为参数错误。
- `/new` 会保留 `--no-highlight` 和非流式输出设置。
- 模型请求的 shell 超时会被 `shell.timeout_seconds` 收敛到上限；`timeout` 不是数字或为 `NaN` 时返回工具错误，而不是让 `float()` 抛异常。
- Web fetch 响应会拒绝非字符串内容，未解析的供应商环境变量占位符会以变量名报错。
- web 工具的 `enabled` 必须是布尔值，`base_url`、端口、超时和结果上限在构造客户端时校验，`count`/`need_content`/`ori_question`/`localization` 在发起请求前校验，响应句柄在 `finally` 中关闭。
- `--no-session` 不能再与 `--continue`/`--session` 同时使用，空的 `--session` 报配置错误，`--max-turns` 的上限为 10000。
- `--cwd` 会覆盖恢复会话的工作区，而不是只对新建会话生效。
- 损坏或非对象的会话头不再抛出 `AttributeError`；`list()` 会跳过它们，并按文件名解析。
- 完整会话 ID 现在会匹配已记录的会话元数据，而不只是缩短后的文件名；`session_id` 不是字符串的元数据不再让 `sessions` 崩溃。
- 会话写入失败会回滚内存中的历史，磁盘状态与后续请求不再不一致；会话文件从第一次写入就使用私有权限，而不是事后再收紧，usage 写入失败也不再丢弃模型的答复。
- `~/.pi` 目录解析失败、`contextWindow` 非法或 `baseUrl` 不是 HTTP(S) URL 时，`import-pi` 报配置错误或跳过该供应商，而不是抛 `ValueError` 或写出坏配置。
- 配置文件与 `AGENTS.md`/`SYSTEM.md` 改用 `utf-8-sig` 读取，BOM 不再进入提示词或首行匹配。
- 供应商：流式与非流式（整段 JSON）响应共用同一套解析，事件流里的错误会作为 `ProviderError` 抛出，工具参数无论以 JSON 字符串还是对象到达都会归一化；Responses 请求不再发送严格服务端会拒绝的空 `role`/`content` 条目。
- 模型返回空答复时会报告任务未完成，而不是当作成功的空回答；单轮失败也不再终止交互式会话，provider 和 I/O 错误会被告知，提示符继续可用。
- 工作区 key 只在 Windows 上做大小写折叠，Linux 上仅大小写不同的两个目录不再共用同一批会话文件；`latest()` 会跳过读不出 meta 的会话文件，而不是让 `--continue` 直接失败。

## 0.3.0 - 2026-10-24

- 从运行时代码中移除供应商主机名检查和硬编码的 web 端点。
- Web 工具的能力、端点、超时、结果上限、内容上限、密钥来源和请求头现在都是供应商配置。
- 把完整的默认配置从 Python 代码移到打包的 `defaults.json`。
- DeepSeek 默认保持 web 工具开启；其他供应商除非显式配置，否则保持关闭。

## 0.2.0 - 2026-10-24

- 新增 DeepSeek 托管的网页搜索和网页抓取工具。
- Web 工具只对官方 DeepSeek API 开放，其他供应商一律屏蔽。
- 新增按供应商区分的工具定义和 web API 回归测试。

## 0.1.0 - 2026-10-24

- 引入 `MinimalCode` 包和 `minimalcode` 命令。
- 新增 PowerShell 7、Windows PowerShell 5.1、bash 和 sh 的 shell 回退。
- 新增 read、write、edit、shell、grep 和 find 工具。
- 新增兼容 OpenAI Chat Completions 与 Responses 的流式供应商支持。
- 新增一条命令迁移兼容的 Pi 供应商和默认模型。
- 新增自动 JSONL 会话、继续会话、用量统计和上下文压缩。
- 新增 `AGENTS.md` 发现、工作区边界、JSON 模式和聚焦测试。
