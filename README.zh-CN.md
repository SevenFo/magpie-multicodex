# CXI for Magpie

在 Magpie 里统一管理多个 Codex 配置。每个实例有自己的名称和 `CODEX_HOME`，可以分别选择模型。

## 安装

需要 macOS 或 Linux，以及 Magpie、Codex CLI、Python 3.9+。插件已内置 cxi，无需另装。

```sh
magpie plugin add github:SevenFo/magpie-multicodex
```

安装后重开终端。打开 Magpie 侧栏的 **CXI for Magpie**，添加一个目录，例如 `~/codex/work`，选择模型后启动：

```sh
cxi work
```

各实例的配置、登录和会话各自保存。主 Codex 继续使用原有配置。切换模型后重新启动实例即可，已运行的后台 daemon 不会自动重启。

## 导入会话

打开侧栏的 **CXI for Magpie**，点击 **导入会话**，选择目标实例和一条最近的 Codex 会话（来自 `~/.codex` 或另一个已注册实例），也可以直接粘贴会话 ID。

- **转换导入**（默认）会在目标实例中生成一条新的 Codex 原生会话，做法与 Magpie 的「换 Agent 继续」一致：保留用户/助手消息、shell 调用及输出、其他工具调用（转为文字）和粘贴的图片；推理内容和厂商加密字段会被丢弃，因此用官方模型产生的会话也可以带到其他 provider。源文件只读。复制界面给出的 `cxi <名称> resume <id>` 命令即可继续。
- **固定 init prompt** 会在目标实例中写入一份 Markdown 对话记录，并给出启动新会话的命令；新会话用固定提示词要求 agent 先阅读这份记录，再继续工作。

实例位于用户主目录内时，适配器的 `config` 和 `dir` 使用 `~/` 路径。Magpie 的断开预览在临时 HOME 中执行，写死的绝对路径会让预览误改真实实例。预览环境不启动管理进程；替换插件包后，旧的 watcher 会退出。

回归检查：`python3 -m unittest discover -s tests -p test_controller.py -v`；安装 Magpie 后可执行 `python3 tests/preview_regression.py`，它只在临时配置中执行断开预览，不调用模型 API。

内置的 [cxi](https://github.com/SevenFo/cxi) 也可以单独安装，适合不使用 Magpie 时。从页面移除实例只取消管理，不删除文件和会话。
