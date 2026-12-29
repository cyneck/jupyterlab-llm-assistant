# Pi Coding Agent for JupyterLab

在 JupyterLab 4 的 Launcher 中打开 **Pi Coding Agent**，即可在主工作区使用 Pi。会话、模型、工具调用和团队任务都通过 Jupyter Server 的 `pi_rpc` 扩展连接 Pi CLI。Python 发行包沿用 `jupyterlab-llm-assistant`，方便原有环境升级。

## 从旧版升级

本分支已移除自研 Chat / Agent 引擎、侧栏、`/llm-assistant/*` 接口和 `llm-assistant` 终端命令。旧版 Jupyter 扩展名保留为兼容入口，同时启用两个名称也只会注册一套 Pi 服务。

- 原有 Pi 会话、模型和审批设置继续使用 Pi 的数据目录。
- 原助手的 `.llm-assistant/` 数据保留在原处。不会自动导入旧密钥、运行旧技能或转换旧会话。请在 Pi 的「配置」中设置模型。
- 终端可直接使用 `pi`。插件内的审批和路径限制只适用于通过本插件发起的操作。

## 从源码安装

在运行 Jupyter Server 的环境中准备 Python、JupyterLab 4、Git 和 Node.js 22.19 或更高版本。以下命令在仓库根目录执行。

```bash
python -m pip install 'jupyterlab>=4' build
npm install -g @earendil-works/pi-coding-agent@1.12.0
jlpm install --immutable
npm run build:prod
python -m build
python -m pip install --upgrade dist/jupyterlab_llm_assistant-0.2.2-py3-none-any.whl
```

将 `PI_RPC_CWD` 设为项目绝对路径，确认 `pi --version` 可用，然后重启 JupyterLab。详见[首次使用和模型配置](docs/QUICKSTART.md)。

## 工作区

- **对话**。用 `@` 引用文件，`/` 调用指令或技能。支持粘贴和上传附件。运行中发送默认排队，可在队列中即时插入。
- **会话**。在历史记录中管理会话，通过 `/tree` 查看完整会话树和分支。当前会话可手动压缩，也可配置自动压缩和重试。
- **开发**。查看文件、Git 差异和工作树。通过团队面板为专家设置角色、模型和工作范围。详见[团队协作](docs/pi-team.md)。
- **安全**。支持绝对和相对只读路径、检查点、审计和紧急停止。普通非 Git 项目默认只初始化本地仓库。自动审批默认关闭，启用后默认跟随主任务模型。详见[安全策略](docs/pi-safety.md)。

## 开发和部署

- [测试、构建和发布](docs/build-and-publish.md)
- [部署与数据保护](docs/SECURITY.md)
- `dockerfile.pi-rpc` 从源码构建 Pi 工作区镜像。`dockerfile` 在 CUDA / Conda 环境中安装预构建 wheel。
- [BSD 3-Clause 许可证](LICENSE)
